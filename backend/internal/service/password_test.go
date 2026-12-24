package service

import (
	"strings"
	"testing"

	"golang.org/x/crypto/bcrypt"
)

func TestPasswordPolicy(t *testing.T) {
	for _, p := range []string{"abcd123", "password", "12345678", "!!!!!!!!", "abc     ", strings.Repeat("a", 30) + "1"} {
		if validPassword(p) {
			t.Fatalf("unexpectedly accepted %q", p)
		}
	}
	for _, p := range []string{"abcd1234", "abcdefgh!", "1234567!", "Pass123!", strings.Repeat("学", 29) + "1"} {
		if !validPassword(p) {
			t.Fatalf("unexpectedly rejected %q", p)
		}
		hash, err := hashPassword(p, bcrypt.MinCost)
		if err != nil || comparePassword(string(hash), p) != nil || comparePassword(string(hash), p+"x") == nil {
			t.Fatal("password round trip failed", err)
		}
	}
}
