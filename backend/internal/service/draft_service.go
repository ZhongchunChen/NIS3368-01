package service

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"strings"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

const (
	DraftModeVerifiedTemplate  = "verified-template"
	TemplateFirstContact       = "first_contact"
	TemplateExploratoryFit     = "exploratory_fit"
	fallbackOutreachTopic      = "your group's research"
	fallbackExperienceSentence = "[Add a sentence about your relevant research or project.]"
	confirmTitlePlaceholder    = "[Confirm title]"
	targetProgramPlaceholder   = "[target program]"
)

var professorTitlePattern = regexp.MustCompile(`(?i)\bprofessor\b`)

// DraftInput holds validated fields for POST /api/v1/drafts.
type DraftInput struct {
	AdvisorID  string
	Experience string
	Variant    int // 1 (first_contact) or 2 (exploratory_fit)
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
// grounded in MySQL faculty records and docs/frontend/outreach_templates.md.
type DraftService struct {
	snapshots *SnapshotService
	faculty   FacultyStore
}

func NewDraftService(snapshots *SnapshotService, faculty FacultyStore) *DraftService {
	return &DraftService{
		snapshots: snapshots,
		faculty:   faculty,
	}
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

	snap, err := s.snapshots.ResolveSnapshot(ctx, "")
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

	advisorTitle, titleVerified := resolveSalutationTitle(row.Faculty.Title)
	surname := extractSurname(dto.Name)
	topic := dto.AcademicField
	if topic == "" || topic == model.FallbackAcademicField {
		topic = fallbackOutreachTopic
	}
	// Guarantee subject stays strictly single-line per docs/frontend/outreach_templates.md.
	topicSingleLine := singleLineText(topic)

	experience := strings.TrimSpace(input.Experience)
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
	if dto.Paper != "" {
		workRef = fmt.Sprintf("%s (for example, \"%s\")", topicSingleLine, singleLineText(dto.Paper))
	}

	var templateID, subject, body string
	if variant == 1 {
		templateID = TemplateFirstContact
		subject = fmt.Sprintf("PhD inquiry — %s", topicSingleLine)
		body = fmt.Sprintf(
			"Dear %s %s,\n\n"+
				"I'm [Your name], a [current role] at [your institution]. I plan to apply to the %s PhD program for [intended start term].\n\n"+
				"I was interested in your work on %s. %s\n\n"+
				"Are you considering new PhD students for [intended start term]?\n\n"+
				"Best regards,\n"+
				"[Your name]",
			advisorTitle,
			surname,
			targetProgramPlaceholder,
			workRef,
			experience,
		)
	} else {
		templateID = TemplateExploratoryFit
		subject = fmt.Sprintf("PhD research fit enquiry — %s", topicSingleLine)
		body = fmt.Sprintf(
			"Dear %s %s,\n\n"+
				"I'm [Your name], a [current role] at [your institution], and I'm exploring %s PhD options for [intended start term].\n\n"+
				"%s Your work on %s made me wonder whether my background could connect with the directions your group plans to pursue.\n\n"+
				"Would a research direction along these lines fit your group's upcoming plans?\n\n"+
				"Best regards,\n"+
				"[Your name]",
			advisorTitle,
			surname,
			targetProgramPlaceholder,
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
		SnapshotDate:  model.FormatDate(snap.SnapshotDate),
	}, nil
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
