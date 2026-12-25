package service

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"strings"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

const (
	DraftModeVerifiedTemplate  = "verified-template"
	DraftModeAITemplate        = "ai-template"
	TemplateFirstContact       = "first_contact"
	TemplateAdvertisedProject  = "advertised_project"
	TemplateExploratoryFit     = "exploratory_fit"
	fallbackOutreachTopic      = "your group's research"
	fallbackExperienceSentence = "[Add a sentence about your relevant research or project.]"
	confirmTitlePlaceholder    = "[Confirm title]"
	targetProgramPlaceholder   = "[target program]"
)

var professorTitlePattern = regexp.MustCompile(`(?i)\bprofessor\b`)

// DraftInput holds validated fields for POST /api/v1/drafts.
type DraftInput struct {
	SnapshotDate           string
	Published              *model.AdvisorDTO
	OfficialTitle, Release string
	AdvisorID              string
	Experience             string
	Variant                int // 1 (first_contact) or 2 (exploratory_fit)
	RequestID              string
	SkipAI                 bool
}

// DraftResultDTO matches POST /api/v1/drafts in docs/frontend/api.md and
// docs/frontend/outreach_templates.md.
type DraftResultDTO struct {
	AdvisorID     string   `json:"advisorId"`
	TemplateID    string   `json:"templateId"`
	Subject       string   `json:"subject"`
	Body          string   `json:"body"`
	MissingFields []string `json:"missingFields"`
	Mode          string   `json:"mode"`
	SnapshotDate  string   `json:"snapshotDate"`
}

// DraftService builds verified plain-text English outreach email drafts
// using the internal AI microservice when available and falling back cleanly
// to deterministic verified templates grounded in MySQL faculty records.
type DraftService struct {
	snapshots *SnapshotService
	faculty   FacultyStore
	ai        AIClient
	log       *zap.Logger
}

func NewDraftService(snapshots *SnapshotService, faculty FacultyStore) *DraftService {
	return &DraftService{
		snapshots: snapshots,
		faculty:   faculty,
	}
}

// WithAIClient attaches the optional internal AI client for template-grounded LLM drafting.
func (s *DraftService) WithAIClient(ai AIClient, log *zap.Logger) *DraftService {
	s.ai = ai
	s.log = log
	return s
}

// HasAI reports whether an internal AI client is configured on this service.
func (s *DraftService) HasAI() bool {
	return s.ai != nil
}

// CreateDraft generates a plain-text outreach draft for a verified advisor.
func (s *DraftService) CreateDraft(ctx context.Context, input DraftInput) (DraftResultDTO, error) {
	variant := input.Variant
	if variant == 0 {
		variant = 1
	}
	if variant != 1 && variant != 2 {
		return DraftResultDTO{}, ErrInvalidParameter
	}

	if input.Published != nil {
		dto := *input.Published
		if dto.ID != input.AdvisorID || input.Release == "" || input.SnapshotDate == "" {
			return DraftResultDTO{}, ErrInvalidParameter
		}
		if s.ai != nil && !input.SkipAI {
			profile := &ReleaseProfile{Release: input.Release, Name: dto.Name, Title: input.OfficialTitle, School: dto.School, Works: []ReleasedWork{}}
			if dto.Directions != model.FallbackDirections {
				profile.Research = dto.Directions
			}
			for _, p := range dto.Papers {
				kind := p.Kind
				if kind == "" {
					kind = "legacy"
				}
				if kind == "published" || kind == "preprint" || kind == "legacy" {
					profile.Works = append(profile.Works, ReleasedWork{Title: p.Title, Year: p.Year, Kind: kind})
				}
			}
			if draft, ok := s.tryAIDraft(ctx, input.SnapshotDate, dto.ID, input.OfficialTitle, profile, strings.TrimSpace(input.Experience), variant, input.RequestID); ok {
				return draft, nil
			}
		}
		return VerifiedTemplate(dto, input.OfficialTitle, input.SnapshotDate, input.Experience, variant), nil
	}

	snap, err := s.snapshots.ResolveSnapshot(ctx, input.SnapshotDate)
	if err != nil {
		return DraftResultDTO{}, err
	}

	row, err := s.faculty.GetFacultyByID(ctx, snap.SnapshotDate, input.AdvisorID)
	if errors.Is(err, repository.ErrNotFound) {
		return DraftResultDTO{}, ErrAdvisorNotFound
	}
	if err != nil {
		return DraftResultDTO{}, err
	}

	if s.ai != nil && !input.SkipAI {
		if aiDraft, ok := s.tryAIDraft(ctx, model.FormatDate(snap.SnapshotDate), row.FacultyID, row.Faculty.Title, nil, strings.TrimSpace(input.Experience), variant, input.RequestID); ok {
			return aiDraft, nil
		}
	}

	hydration, err := s.faculty.HydrateFaculty(ctx, snap.SnapshotDate, []string{row.FacultyID})
	if err != nil {
		return DraftResultDTO{}, err
	}

	dto := model.BuildAdvisorDTO(
		row.Faculty,
		row.SchoolNameEN,
		hydration.EvidenceByFaculty[row.FacultyID],
		hydration.AdmissionsByFaculty[row.FacultyID],
		hydration.PublicationsByFaculty[row.FacultyID],
	)

	return VerifiedTemplate(dto, row.Faculty.Title, model.FormatDate(snap.SnapshotDate), input.Experience, variant), nil
}

// VerifiedTemplate never loads mutable database state.
func VerifiedTemplate(dto model.AdvisorDTO, title, date, rawExperience string, variant int) DraftResultDTO {
	return ProgramTemplate(dto, title, date, rawExperience, variant, false)
}

func ProgramTemplate(dto model.AdvisorDTO, title, date, rawExperience string, variant int, masters bool) DraftResultDTO {
	degree := "PhD"
	if masters {
		degree = "MS"
	}
	advisorTitle, titleVerified := resolveSalutationTitle(title)
	surname := extractSurname(dto.Name)
	topic := dto.AcademicField
	if topic == "" || topic == model.FallbackAcademicField {
		topic = fallbackOutreachTopic
	}
	// Guarantee subject stays strictly single-line per docs/frontend/outreach_templates.md.
	topicSingleLine := singleLineText(topic)

	experience := strings.TrimSpace(rawExperience)
	missing := make([]string, 0, 7)
	if !titleVerified {
		missing = append(missing, "advisor_title")
	}
	if surname == "" {
		surname = "[Confirm surname]"
		missing = append(missing, "advisor_surname")
	}
	missing = append(missing, "applicant_name", "applicant_role", "applicant_institution", "program", "start_term")
	if experience == "" {
		experience = fallbackExperienceSentence
		missing = append(missing, "applicant_project")
	}

	workRef := topicSingleLine
	if dto.Paper != "" && (len(dto.Papers) == 0 || dto.Papers[0].Kind != "other") {
		label := "for example"
		if len(dto.Papers) > 0 && dto.Papers[0].Kind == "preprint" {
			label = "including the preprint"
		}
		workRef = fmt.Sprintf("%s (%s \"%s\")", topicSingleLine, label, singleLineText(dto.Paper))
	}

	var templateID, subject, body string
	if variant == 1 {
		templateID = TemplateFirstContact
		subject = fmt.Sprintf("%s inquiry — %s", degree, topicSingleLine)
		body = fmt.Sprintf(
			"Dear %s %s,\n\n"+
				"I'm [Your name], a [current role] at [your institution]. I plan to apply to the %s %s program for [intended start term].\n\n"+
				"I was interested in your work on %s. %s\n\n"+
				"Are you considering new %s students for [intended start term]?\n\n"+
				"Best regards,\n"+
				"[Your name]",
			advisorTitle,
			surname,
			targetProgramPlaceholder,
			degree,
			workRef,
			experience,
			degree,
		)
	} else {
		templateID = TemplateExploratoryFit
		subject = fmt.Sprintf("%s research fit enquiry — %s", degree, topicSingleLine)
		body = fmt.Sprintf(
			"Dear %s %s,\n\n"+
				"I'm [Your name], a [current role] at [your institution], and I'm exploring %s %s options for [intended start term].\n\n"+
				"%s Your work on %s made me wonder whether my background could connect with the directions your group plans to pursue.\n\n"+
				"Would a research direction along these lines fit your group's upcoming plans?\n\n"+
				"Best regards,\n"+
				"[Your name]",
			advisorTitle,
			surname,
			targetProgramPlaceholder,
			degree,
			experience,
			workRef,
		)
	}

	return DraftResultDTO{
		AdvisorID:     dto.ID,
		TemplateID:    templateID,
		Subject:       singleLineText(subject),
		Body:          body,
		MissingFields: missing,
		Mode:          DraftModeVerifiedTemplate,
		SnapshotDate:  date,
	}
}

func (s *DraftService) tryAIDraft(
	ctx context.Context,
	snapDateStr, advisorID, title string,
	profile *ReleaseProfile,
	experience string,
	variant int,
	requestID string,
) (DraftResultDTO, bool) {

	aiRes, err := s.ai.CreateDraft(ctx, AIDraftRequest{
		Profile: profile, SnapshotDate: snapDateStr,
		AdvisorID:  advisorID,
		Experience: experience,
		Variant:    variant,
		CVAttached: false,
		RequestID:  requestID,
	})
	if err != nil {
		// Preserve the selected evidence when the model service fails.
		if s.log != nil {
			s.log.Warn("ai draft generation failed, falling back to verified template",
				zap.String("request_id", requestID),
				zap.String("advisor_id", advisorID),
				zap.Error(err),
			)
		}
		return DraftResultDTO{}, false
	}

	subject := singleLineText(aiRes.Subject)
	body := strings.TrimSpace(aiRes.Body)
	if aiRes.AdvisorID != advisorID || subject == "" || body == "" || len([]rune(subject)) > 200 || len([]rune(body)) > 10000 {
		if s.log != nil {
			s.log.Warn("invalid AI draft, falling back to verified template",
				zap.String("request_id", requestID),
				zap.String("advisor_id", advisorID),
			)
		}
		return DraftResultDTO{}, false
	}

	templateID := aiRes.TemplateID
	switch templateID {
	case TemplateFirstContact, TemplateAdvertisedProject, TemplateExploratoryFit:
	default:
		if variant == 2 {
			templateID = TemplateExploratoryFit
		} else {
			templateID = TemplateFirstContact
		}
	}

	_, titleVerified := resolveSalutationTitle(title)
	missing := make([]string, 0, len(aiRes.MissingFields)+1)
	seen := make(map[string]struct{}, len(aiRes.MissingFields)+1)
	addMissing := func(field string) {
		cleaned := strings.TrimSpace(field)
		if cleaned == "" {
			return
		}
		if _, ok := seen[cleaned]; !ok {
			seen[cleaned] = struct{}{}
			missing = append(missing, cleaned)
		}
	}
	if !titleVerified {
		addMissing("advisor_title")
	}
	for _, m := range aiRes.MissingFields {
		addMissing(m)
	}

	return DraftResultDTO{
		AdvisorID:     advisorID,
		TemplateID:    templateID,
		Subject:       subject,
		Body:          body,
		MissingFields: missing,
		Mode:          DraftModeAITemplate,
		SnapshotDate:  snapDateStr,
	}, true
}

// resolveSalutationTitle returns "Professor" only when the advisor's verified
// official title explicitly establishes a professorial rank; otherwise it
// returns a placeholder so the applicant confirms the appropriate title.
func resolveSalutationTitle(officialTitle string) (string, bool) {
	if professorTitlePattern.MatchString(officialTitle) {
		return "Professor", true
	}
	return confirmTitlePlaceholder, false
}

func extractSurname(name string) string {
	words := strings.Fields(name)
	if len(words) == 0 {
		return ""
	}
	return words[len(words)-1]
}

func singleLineText(s string) string {
	return strings.Join(strings.Fields(s), " ")
}
