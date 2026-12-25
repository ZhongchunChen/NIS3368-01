package private

import (
	"errors"
	"fmt"
	"net"
	"strings"
	"testing"

	"github.com/go-sql-driver/mysql"
)

func TestMySQLFailure(t *testing.T) {
	for _, tc := range []struct {
		err  error
		want string
	}{
		{&mysql.MySQLError{Number: 1045, Message: "sensitive"}, "1045"},
		{&mysql.MySQLError{Number: 1044}, "1044"},
		{&net.DNSError{Name: "sensitive"}, "DNS"},
		{errors.New("sensitive"), "connection setup failed"},
	} {
		got := mysqlFailure(fmt.Errorf("sensitive: %w", tc.err))
		if !strings.Contains(got, tc.want) || strings.Contains(got, "sensitive") {
			t.Errorf("unexpected diagnostic %q", got)
		}
	}
}
