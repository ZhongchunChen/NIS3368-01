package config

import (
	"reflect"
	"strings"
	"testing"
	"time"
)

func mapLookup(values map[string]string) func(string) (string, bool) {
	return func(key string) (string, bool) {
		v, ok := values[key]
		return v, ok
	}
}

func TestLoadFromEnv_Defaults(t *testing.T) {
	cfg, err := LoadFromEnv(mapLookup(nil))
	if err != nil {
		t.Fatalf("expected default config to load, got error: %v", err)
	}

	if cfg.AppEnv != "development" {
		t.Errorf("AppEnv = %q, want development", cfg.AppEnv)
	}
	if cfg.Timezone != DefaultTimezone {
		t.Errorf("Timezone = %q, want %q", cfg.Timezone, DefaultTimezone)
	}
	if cfg.Location == nil || cfg.Location.String() != DefaultTimezone {
		t.Errorf("Location = %v, want %q", cfg.Location, DefaultTimezone)
	}
	if cfg.Server.Addr() != "127.0.0.1:8080" {
		t.Errorf("Server.Addr() = %q, want 127.0.0.1:8080", cfg.Server.Addr())
	}
	wantHosts := []string{"127.0.0.1:8080", "localhost:8080"}
	if !reflect.DeepEqual(cfg.Security.AllowedHosts, wantHosts) {
		t.Errorf("AllowedHosts = %v, want %v", cfg.Security.AllowedHosts, wantHosts)
	}
	wantOrigins := []string{"http://127.0.0.1:8080", "http://localhost:8080"}
	if !reflect.DeepEqual(cfg.Security.AllowedOrigins, wantOrigins) {
		t.Errorf("AllowedOrigins = %v, want %v", cfg.Security.AllowedOrigins, wantOrigins)
	}
	if cfg.Security.MaxJSONBodyBytes != DefaultMaxJSONBodyBytes {
		t.Errorf("MaxJSONBodyBytes = %d, want %d", cfg.Security.MaxJSONBodyBytes, DefaultMaxJSONBodyBytes)
	}
	if cfg.Log.Level != "debug" {
		t.Errorf("Log.Level = %q, want debug", cfg.Log.Level)
	}
	if !strings.Contains(cfg.MySQL.DSN, "loc=Asia%2FShanghai") {
		t.Errorf("MySQL.DSN = %q, expected Asia/Shanghai loc param", cfg.MySQL.DSN)
	}
	if !strings.Contains(cfg.MySQL.DSN, "time_zone=%27%2B08%3A00%27") {
		t.Errorf("MySQL.DSN = %q, expected +08:00 time_zone param", cfg.MySQL.DSN)
	}
	if cfg.Redis.Addr != "127.0.0.1:6379" {
		t.Errorf("Redis.Addr = %q, want 127.0.0.1:6379", cfg.Redis.Addr)
	}
	if cfg.JWT.AccessTTL != 120*time.Minute {
		t.Errorf("JWT.AccessTTL = %v, want 120m", cfg.JWT.AccessTTL)
	}
	if cfg.AI.MaxUploadMB != 10 {
		t.Errorf("AI.MaxUploadMB = %d, want 10", cfg.AI.MaxUploadMB)
	}
}

func TestLoadFromEnv_ExplicitOverrides(t *testing.T) {
	env := map[string]string{
		"APP_ENV":                "production",
		"TZ":                     "Asia/Shanghai",
		"BACKEND_HOST":           "0.0.0.0",
		"BACKEND_PORT":           "9090",
		"ALLOWED_HOSTS":          "Jiaoliu.Example.com, 127.0.0.1:9090",
		"ALLOWED_ORIGINS":        "https://jiaoliu.example.com",
		"LOG_LEVEL":              "warn",
		"MYSQL_DSN":              "u:p@tcp(mysql:3306)/jiaoliu?parseTime=true",
		"REDIS_ADDR":             "redis:6379",
		"REDIS_PASSWORD":         "prod-redis-strong-secret-2026",
		"REDIS_DB":               "2",
		"JWT_SECRET":             "super-secret-key-for-production-test",
		"JWT_ISSUER":             "jiaoliu-prod",
		"JWT_ACCESS_TTL_MINUTES": "60",
		"AI_SERVICE_URL":         "http://ai:8000",
		"INTERNAL_API_TOKEN":     "prod-internal-api-token-2026",
		"AI_MAX_UPLOAD_MB":       "20",
	}

	cfg, err := LoadFromEnv(mapLookup(env))
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if cfg.Server.Addr() != "0.0.0.0:9090" {
		t.Errorf("Server.Addr() = %q, want 0.0.0.0:9090", cfg.Server.Addr())
	}
	wantHosts := []string{"jiaoliu.example.com", "127.0.0.1:9090"}
	if !reflect.DeepEqual(cfg.Security.AllowedHosts, wantHosts) {
		t.Errorf("AllowedHosts = %v, want %v", cfg.Security.AllowedHosts, wantHosts)
	}
	if cfg.Log.Level != "warn" {
		t.Errorf("Log.Level = %q, want warn", cfg.Log.Level)
	}
	if cfg.MySQL.DSN != env["MYSQL_DSN"] {
		t.Errorf("MySQL.DSN = %q, want %q", cfg.MySQL.DSN, env["MYSQL_DSN"])
	}
	if cfg.Redis.Addr != "redis:6379" || cfg.Redis.DB != 2 {
		t.Errorf("Redis = %+v, unexpected values", cfg.Redis)
	}
	if cfg.JWT.AccessTTL != 60*time.Minute {
		t.Errorf("JWT.AccessTTL = %v, want 60m", cfg.JWT.AccessTTL)
	}
	if cfg.AI.MaxUploadMB != 20 {
		t.Errorf("AI.MaxUploadMB = %d, want 20", cfg.AI.MaxUploadMB)
	}
}

func TestLoadFromEnv_ValidationErrors(t *testing.T) {
	cases := []struct {
		name string
		env  map[string]string
	}{
		{
			name: "invalid app env",
			env:  map[string]string{"APP_ENV": "staging"},
		},
		{
			name: "invalid timezone",
			env:  map[string]string{"TZ": "Not/A_Timezone"},
		},
		{
			name: "invalid port zero",
			env:  map[string]string{"BACKEND_PORT": "0"},
		},
		{
			name: "invalid port too large",
			env:  map[string]string{"BACKEND_PORT": "70000"},
		},
		{
			name: "invalid port non-numeric",
			env:  map[string]string{"BACKEND_PORT": "abc"},
		},
		{
			name: "invalid log level",
			env:  map[string]string{"LOG_LEVEL": "verbose"},
		},
		{
			name: "negative redis db",
			env:  map[string]string{"REDIS_DB": "-1"},
		},
		{
			name: "zero jwt ttl",
			env:  map[string]string{"JWT_ACCESS_TTL_MINUTES": "0"},
		},
		{
			name: "upload size above limit",
			env:  map[string]string{"AI_MAX_UPLOAD_MB": "100"},
		},
		{
			name: "production missing jwt secret",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_HOSTS":      "jiaoliu.example.com",
				"ALLOWED_ORIGINS":    "https://jiaoliu.example.com",
				"MYSQL_DSN":          "u:strongpass@tcp(mysql:3306)/jiaoliu?parseTime=true",
				"REDIS_PASSWORD":     "prod-redis-strong-secret",
				"INTERNAL_API_TOKEN": "prod-internal-api-token-2026",
			},
		},
		{
			name: "production placeholder jwt secret",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_HOSTS":      "jiaoliu.example.com",
				"ALLOWED_ORIGINS":    "https://jiaoliu.example.com",
				"MYSQL_DSN":          "u:strongpass@tcp(mysql:3306)/jiaoliu?parseTime=true",
				"REDIS_PASSWORD":     "prod-redis-strong-secret",
				"JWT_SECRET":         "dev-insecure-jwt-secret-change-me",
				"INTERNAL_API_TOKEN": "prod-internal-api-token-2026",
			},
		},
		{
			name: "production short jwt secret",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_HOSTS":      "jiaoliu.example.com",
				"ALLOWED_ORIGINS":    "https://jiaoliu.example.com",
				"MYSQL_DSN":          "u:strongpass@tcp(mysql:3306)/jiaoliu?parseTime=true",
				"REDIS_PASSWORD":     "prod-redis-strong-secret",
				"JWT_SECRET":         "too-short-secret",
				"INTERNAL_API_TOKEN": "prod-internal-api-token-2026",
			},
		},
		{
			name: "production missing allowed hosts",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_ORIGINS":    "https://jiaoliu.example.com",
				"MYSQL_DSN":          "u:strongpass@tcp(mysql:3306)/jiaoliu?parseTime=true",
				"REDIS_PASSWORD":     "prod-redis-strong-secret",
				"JWT_SECRET":         "super-secret-key-for-production-test",
				"INTERNAL_API_TOKEN": "prod-internal-api-token-2026",
			},
		},
		{
			name: "production missing allowed origins",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_HOSTS":      "jiaoliu.example.com",
				"MYSQL_DSN":          "u:strongpass@tcp(mysql:3306)/jiaoliu?parseTime=true",
				"REDIS_PASSWORD":     "prod-redis-strong-secret",
				"JWT_SECRET":         "super-secret-key-for-production-test",
				"INTERNAL_API_TOKEN": "prod-internal-api-token-2026",
			},
		},
		{
			name: "production placeholder internal token",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_HOSTS":      "jiaoliu.example.com",
				"ALLOWED_ORIGINS":    "https://jiaoliu.example.com",
				"MYSQL_DSN":          "u:strongpass@tcp(mysql:3306)/jiaoliu?parseTime=true",
				"REDIS_PASSWORD":     "prod-redis-strong-secret",
				"JWT_SECRET":         "super-secret-key-for-production-test",
				"INTERNAL_API_TOKEN": "dev-insecure-internal-token-change-me",
			},
		},
		{
			name: "production placeholder redis password",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_HOSTS":      "jiaoliu.example.com",
				"ALLOWED_ORIGINS":    "https://jiaoliu.example.com",
				"MYSQL_DSN":          "u:strongpass@tcp(mysql:3306)/jiaoliu?parseTime=true",
				"REDIS_PASSWORD":     "change-me-redis-password",
				"JWT_SECRET":         "super-secret-key-for-production-test",
				"INTERNAL_API_TOKEN": "prod-internal-api-token-2026",
			},
		},
		{
			name: "production placeholder mysql password",
			env: map[string]string{
				"APP_ENV":            "production",
				"ALLOWED_HOSTS":      "jiaoliu.example.com",
				"ALLOWED_ORIGINS":    "https://jiaoliu.example.com",
				"MYSQL_PASSWORD":     "change-me-mysql-password",
				"REDIS_PASSWORD":     "prod-redis-strong-secret",
				"JWT_SECRET":         "super-secret-key-for-production-test",
				"INTERNAL_API_TOKEN": "prod-internal-api-token-2026",
			},
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := LoadFromEnv(mapLookup(tc.env)); err == nil {
				t.Fatalf("expected error for case %q, got nil", tc.name)
			}
		})
	}
}

func TestNewLogger(t *testing.T) {
	cfg, err := LoadFromEnv(mapLookup(map[string]string{"APP_ENV": "test", "LOG_LEVEL": "info"}))
	if err != nil {
		t.Fatalf("LoadFromEnv failed: %v", err)
	}
	logger, err := NewLogger(cfg)
	if err != nil {
		t.Fatalf("NewLogger failed: %v", err)
	}
	defer func() { _ = logger.Sync() }()
}

func TestProductionGateway(t *testing.T) {
	for _, origin := range []string{"http://example.test", "https://*.example.test", "https://example.test/path"} {
		cfg := Config{AppEnv: "production"}
		cfg.Security.AllowedOrigins = []string{origin}
		if err := cfg.validate(); err == nil || !strings.Contains(err.Error(), "HTTPS") {
			t.Fatalf("%s %v", origin, err)
		}
	}
	if !hasInsecureDSNPassword("root@tcp(mysql:3306)/jiaoliu") {
		t.Fatal("empty db password")
	}
}

func TestMatchingSwitch(t *testing.T) {
	const key = "V2_MATCHING_ENABLED"
	cfg, err := LoadFromEnv(mapLookup(map[string]string{key: "false"}))
	if err != nil || !cfg.DisableMatching {
		t.Fatal(key, err)
	}
	if _, err = LoadFromEnv(mapLookup(map[string]string{key: "invalid"})); err == nil {
		t.Fatal(key)
	}
}

func TestAILimit(t *testing.T) {
	for _, invalid := range []string{"0", "129", "bad"} {
		if _, err := LoadFromEnv(mapLookup(map[string]string{"AI_MAX_IN_FLIGHT": invalid})); err == nil {
			t.Fatal(invalid)
		}
	}
	cfg, err := LoadFromEnv(mapLookup(map[string]string{"AI_MAX_IN_FLIGHT": "3"}))
	if err != nil || cfg.AI.MaxInFlight != 3 {
		t.Fatal(err, cfg.AI.MaxInFlight)
	}
}

func TestV2DisciplineAllowlist(t *testing.T) {
	cfg, err := LoadFromEnv(mapLookup(nil))
	if err != nil || !reflect.DeepEqual(cfg.V2Disciplines, []string{"cs", "math", "microelectronics", "bio"}) {
		t.Fatal(err, cfg.V2Disciplines)
	}
	cfg, err = LoadFromEnv(mapLookup(map[string]string{"V2_DISCIPLINES": "CS, Math,cs"}))
	if err != nil || !reflect.DeepEqual(cfg.V2Disciplines, []string{"cs", "math"}) {
		t.Fatal(err, cfg.V2Disciplines)
	}
	if _, err := LoadFromEnv(mapLookup(map[string]string{"V2_DISCIPLINES": "cs,history"})); err == nil {
		t.Fatal("unknown subject accepted")
	}
	if _, err := LoadFromEnv(mapLookup(map[string]string{"V2_DISCIPLINES": ", ,"})); err == nil {
		t.Fatal("empty list accepted")
	}
}

func TestResultCacheConfig(t *testing.T) {
	for _, addr := range []string{"127.0.0.1:6379", "missing-port", "cache:0", "cache:65536"} {
		if _, err := LoadFromEnv(mapLookup(map[string]string{"RESULT_REDIS_ADDR": addr})); err == nil {
			t.Error(addr)
		}
	}
	for _, env := range []map[string]string{{"RESULT_REDIS_PASSWORD": "orphan"}, {"APP_ENV": "production", "RESULT_REDIS_ADDR": "secondary:6379", "RESULT_REDIS_PASSWORD": "change-me"}} {
		if _, err := LoadFromEnv(mapLookup(env)); err == nil || !strings.Contains(err.Error(), "RESULT_REDIS_PASSWORD") {
			t.Error(err)
		}
	}
	cfg, err := LoadFromEnv(mapLookup(map[string]string{"RESULT_REDIS_ADDR": "secondary:6379", "RESULT_REDIS_PASSWORD": "test-only"}))
	if err != nil || cfg.ResultRedis.Addr != "secondary:6379" || cfg.ResultRedis.Password != "test-only" || cfg.Redis.Password == "test-only" {
		t.Fatal(err)
	}
}
