package main

import (
	"errors"
	"fmt"
	"strings"
	"testing"

	"github.com/go-sql-driver/mysql"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/ops"
)

func TestProvisionFailure(t *testing.T) {
	for _, tc := range []struct {
		err  error
		want string
	}{
		{&mysql.MySQLError{Number: 1062, Message: "sensitive"}, "already exists"},
		{&mysql.MySQLError{Number: 1142, Message: "sensitive"}, "jl_admin"},
		{errors.New("sensitive"), "internal error"},
	} {
		got := provisionFailure(fmt.Errorf("sensitive: %w", tc.err))
		if !strings.Contains(got, tc.want) || strings.Contains(got, "sensitive") {
			t.Errorf("unexpected error %q", got)
		}
	}
}

func TestProvisionInvalidPassword(t *testing.T) {
	s := ops.Server{}
	for _, pw := range []string{"", "short", strings.Repeat("字", 25)} {
		_, _, err := s.Provision("operator", "owner", pw, "initial-setup", false)
		if err == nil || !strings.Contains(provisionFailure(err), "password") {
			t.Error("expected password error")
		}
	}
}
