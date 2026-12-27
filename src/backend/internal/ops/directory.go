package ops

import (
	"errors"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/go-sql-driver/mysql"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
)

// Detail is a public ID. Only a single-user view needs a quota lookup.
type directoryFilter struct {
	Query, School, Edu, Status, Detail string
	Page, Size                         int
}

func (f *directoryFilter) valid() bool {
	f.Query = strings.TrimSpace(f.Query)
	f.School = strings.TrimSpace(f.School)
	if f.Size == 0 {
		f.Size = 20
	}
	return (f.Size == 20 || f.Size == 50 || f.Size == 100) &&
		f.Page >= 0 && f.Page <= 10000000 &&
		(f.Status == "" || f.Status == "1" || f.Status == "2") &&
		(f.Edu == "" || f.Edu == "0" || f.Edu == "1") &&
		utf8.RuneCountInString(f.Query) <= 128 && utf8.RuneCountInString(f.School) <= 160 &&
		len(f.Detail) <= 36
}

type directoryUser struct {
	PublicID  string     `json:"public_id"`
	Nickname  string     `json:"nickname"`
	Email     string     `json:"-"`
	Masked    string     `gorm:"-" json:"email"`
	School    string     `json:"school"`
	Verified  *time.Time `json:"email_verified_at"`
	Edu       uint8      `json:"is_edu_verified"`
	Tier      uint8      `json:"ai_quota_tier"`
	Status    uint8      `json:"status"`
	CreatedAt time.Time  `json:"created_at"`
}

type userTotals struct {
	Total   int64 `json:"total"`
	Today   int64 `json:"today"`
	Campus  int64 `json:"campus"`
	Blocked int64 `json:"blocked"`
}

const directoryColumns = `u.public_id,u.email,COALESCE(d.school,'') school,
 u.email_verified_at verified,u.is_edu_verified edu,u.ai_quota_tier tier,u.status,u.created_at`

const directoryFrom = ` FROM users u LEFT JOIN campus_domains d
 ON u.email_verified_at IS NOT NULL AND u.is_edu_verified=1
 AND BINARY d.domain=LOWER(SUBSTRING_INDEX(u.email,'@',-1))
 WHERE u.deleted_at IS NULL`

func (f directoryFilter) conditions(nicknames bool) (string, []any) {
	if f.Detail != "" {
		return directoryFrom + " AND BINARY u.public_id=?", []any{f.Detail}
	}
	sql := directoryFrom
	var args []any
	if f.Query != "" {
		// Search literal text, including '%' and '_'. Only match full email addresses.
		sql += " AND (LOCATE(?,u.public_id)>0 OR BINARY u.email=?"
		args = append(args, f.Query, strings.ToLower(f.Query))
		if nicknames {
			sql += " OR LOCATE(?,u.nickname)>0"
			args = append(args, f.Query)
		}
		sql += ")"
	}
	if f.School != "" {
		sql += " AND LOCATE(?,d.school)>0"
		args = append(args, f.School)
	}
	if f.Status != "" {
		sql += " AND u.status=?"
		args = append(args, f.Status)
	}
	if f.Edu != "" {
		sql += " AND u.is_edu_verified=?"
		args = append(args, f.Edu)
	}
	return sql, args
}

func (s *Server) directory(db *gorm.DB, v session, f directoryFilter, requestID string) (data, error) {
	if v.Role != "owner" || !f.valid() {
		return nil, denied
	}
	out, err := s.directoryRows(db, v, f, requestID, true)
	// Existing jl_admin installations may lack SELECT(nickname) until roles.sql is applied.
	var dbErr *mysql.MySQLError
	if errors.As(err, &dbErr) && dbErr.Number == 1143 {
		return s.directoryRows(db, v, f, requestID, false)
	}
	return out, err
}

func (s *Server) directoryRows(db *gorm.DB, v session, f directoryFilter, requestID string, nicknames bool) (data, error) {
	var totals userTotals
	var count int64
	items := []directoryUser{}
	from, args := f.conditions(nicknames)
	columns := "SELECT " + directoryColumns
	if nicknames {
		columns += ",u.nickname"
	}
	err := db.Transaction(func(tx *gorm.DB) error {
		if f.Detail != "" {
			if err := tx.Raw(columns+from, args...).Scan(&items).Error; err != nil || len(items) == 0 {
				return err
			}
			return audit(tx, v.Name, items[0].PublicID, "user.detail", "", requestID, "ok", "", "")
		}
		if err := tx.Raw(`SELECT COUNT(id) total,COUNT(IF(created_at>=CURDATE(),1,NULL)) today,
 COUNT(IF(is_edu_verified=1,1,NULL)) campus,COUNT(IF(status=2,1,NULL)) blocked
 FROM users WHERE deleted_at IS NULL`).Scan(&totals).Error; err != nil {
			return err
		}
		count = totals.Total
		if len(args) != 0 {
			if err := tx.Raw("SELECT COUNT(u.id)"+from, args...).Scan(&count).Error; err != nil {
				return err
			}
		}
		// Return the previous page if the last item just left a filtered view.
		f.Page = min(f.Page, int(max(count-1, 0)/int64(f.Size)))
		if err := tx.Raw(columns+from+" ORDER BY u.created_at DESC,u.id DESC LIMIT ? OFFSET ?",
			append(args, f.Size, f.Page*f.Size)...).Scan(&items).Error; err != nil {
			return err
		}
		return audit(tx, v.Name, "users", "user.list", "", requestID, "ok", "", "")
	})
	if err != nil {
		return nil, err
	}
	for i := range items {
		items[i].Masked = mailer.Mask(items[i].Email)
	}
	if f.Detail == "" {
		return data{"items": items, "total": count, "summary": totals, "page": f.Page, "size": f.Size, "nicknames": nicknames}, nil
	}
	out := data{"items": items}
	if len(items) > 0 && s.Quota != nil {
		// Missing optional quota telemetry must never turn into a false zero.
		if quota, err := s.Quota.Status(db.Statement.Context, items[0].PublicID, items[0].Tier); err == nil {
			out["quota"] = quota
		}
	}
	return out, nil
}
