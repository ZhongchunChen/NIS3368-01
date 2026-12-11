package model

import (
	"database/sql/driver"
	"encoding/json"
	"fmt"
	"time"
)

// JSONRaw stores raw JSON column values from MySQL JSON columns and supports
// both non-null and NULL database values cleanly.
type JSONRaw json.RawMessage

// Value implements driver.Valuer.
func (j JSONRaw) Value() (driver.Value, error) {
	if len(j) == 0 {
		return nil, nil
	}
	return string(j), nil
}

// Scan implements sql.Scanner.
func (j *JSONRaw) Scan(value any) error {
	if value == nil {
		*j = nil
		return nil
	}
	switch v := value.(type) {
	case []byte:
		cp := make([]byte, len(v))
		copy(cp, v)
		*j = JSONRaw(cp)
		return nil
	case string:
		*j = JSONRaw([]byte(v))
		return nil
	default:
		return fmt.Errorf("cannot scan %T into JSONRaw", value)
	}
}

// MarshalJSON outputs raw JSON or null when empty.
func (j JSONRaw) MarshalJSON() ([]byte, error) {
	if len(j) == 0 {
		return []byte("null"), nil
	}
	return json.RawMessage(j).MarshalJSON()
}

// UnmarshalJSON stores raw JSON bytes.
func (j *JSONRaw) UnmarshalJSON(data []byte) error {
	if j == nil {
		return fmt.Errorf("JSONRaw: UnmarshalJSON on nil pointer")
	}
	cp := make([]byte, len(data))
	copy(cp, data)
	*j = JSONRaw(cp)
	return nil
}

// FormatDate formats a DATE column value as YYYY-MM-DD.
func FormatDate(t time.Time) string {
	if t.IsZero() {
		return ""
	}
	return t.Format("2006-01-02")
}

// FormatDatePtr formats a nullable DATE column value as YYYY-MM-DD or "".
func FormatDatePtr(t *time.Time) string {
	if t == nil || t.IsZero() {
		return ""
	}
	return t.Format("2006-01-02")
}
