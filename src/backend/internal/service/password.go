package service

import (
	"crypto/sha256"
	"encoding/base64"
	"strings"
	"unicode"
	"unicode/utf8"

	"golang.org/x/crypto/bcrypt"
)

func validPassword(p string) bool {
	if n := utf8.RuneCountInString(p); n < 8 || n > 30 {
		return false
	}
	var digits, letters, symbols bool
	for _, r := range p {
		switch {
		case unicode.IsDigit(r):
			digits = true
		case unicode.IsLetter(r):
			letters = true
		case unicode.IsPunct(r) || unicode.IsSymbol(r):
			symbols = true
		}
	}
	return digits && letters || digits && symbols || letters && symbols
}

// bcrypt accepts at most 72 bytes. Mark prehashed long UTF-8 passwords
// explicitly so a literal digest cannot be used to log in.
const longPasswordPrefix = "sha256:"

func passwordDigest(p string) []byte {
	d := sha256.Sum256([]byte(p))
	return []byte(base64.StdEncoding.EncodeToString(d[:]))
}
func hashPassword(p string, cost int) ([]byte, error) {
	if len(p) <= 72 {
		return bcrypt.GenerateFromPassword([]byte(p), cost)
	}
	hash, err := bcrypt.GenerateFromPassword(passwordDigest(p), cost)
	if err != nil {
		return nil, err
	}
	return append([]byte(longPasswordPrefix), hash...), nil
}
func comparePassword(hash, p string) error {
	if raw, ok := strings.CutPrefix(hash, longPasswordPrefix); ok {
		return bcrypt.CompareHashAndPassword([]byte(raw), passwordDigest(p))
	}
	if len(p) > 72 {
		return bcrypt.ErrPasswordTooLong
	}
	return bcrypt.CompareHashAndPassword([]byte(hash), []byte(p))
}
