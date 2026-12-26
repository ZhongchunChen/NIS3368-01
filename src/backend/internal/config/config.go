package config

import (
	"errors"
	"fmt"
	"net"
	"net/url"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"
	"github.com/joho/godotenv"
	"go.uber.org/zap"
	"go.uber.org/zap/zapcore"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/subjects"
)

const (
	DefaultTimezone         = "Asia/Shanghai"
	DefaultMaxJSONBodyBytes = 16 * 1024 // 16 KiB per docs/frontend/api.md (S07)
)

// Config holds all runtime configuration for the backend service.
type Config struct {
	ResultRedis      RedisConfig
	AppEnv           string
	DisableLegacyAPI bool
	DisableMatching  bool
	V2Disciplines    []string
	Timezone         string
	Location         *time.Location
	Server           ServerConfig
	Security         SecurityConfig
	RateLimit        RateLimitConfig
	Quota            QuotaConfig
	Cache            CacheConfig
	Log              LogConfig
	MySQL            MySQLConfig
	Redis            RedisConfig
	JWT              JWTConfig
	AI               AIConfig
}

type RateLimitConfig struct {
	GenerationPerMin int
	AuthPerMin       int
}

type QuotaConfig struct {
	Tier1Daily int
	Tier2Daily int
}

type CacheConfig struct {
	QueryTTL time.Duration
}

type ServerConfig struct {
	Host              string
	Port              int
	ReadHeaderTimeout time.Duration
	ReadTimeout       time.Duration
	WriteTimeout      time.Duration
	IdleTimeout       time.Duration
	ShutdownTimeout   time.Duration
}

type SecurityConfig struct {
	AllowedHosts     []string
	AllowedOrigins   []string
	TrustedProxies   []string
	MaxJSONBodyBytes int64
}

type LogConfig struct {
	Level string
}

type MySQLConfig struct {
	DSN string
}

type RedisConfig struct {
	TLS      bool
	Addr     string
	Password string
	DB       int
}

type JWTConfig struct {
	Secret    string
	Issuer    string
	AccessTTL time.Duration
}

type AIConfig struct {
	MaxInFlight   int
	ServiceURL    string
	InternalToken string
	MaxUploadMB   int
	Timeout       time.Duration
}

// Addr returns the host:port bind address for the HTTP server.
func (s ServerConfig) Addr() string {
	return net.JoinHostPort(s.Host, strconv.Itoa(s.Port))
}

// Load loads optional .env files (without overriding existing environment
// variables) and parses runtime configuration from the process environment.
func Load() (Config, error) {
	_ = godotenv.Load(".env", "../.env")
	return LoadFromEnv(os.LookupEnv)
}

// LoadFromEnv parses and validates configuration using the supplied env lookup function.
func LoadFromEnv(lookup func(string) (string, bool)) (Config, error) {
	getStr := func(key, fallback string) string {
		if v, ok := lookup(key); ok {
			trimmed := strings.TrimSpace(v)
			if trimmed != "" {
				return trimmed
			}
		}
		return fallback
	}

	getInt := func(key string, fallback int) (int, error) {
		raw, ok := lookup(key)
		if !ok || strings.TrimSpace(raw) == "" {
			return fallback, nil
		}
		n, err := strconv.Atoi(strings.TrimSpace(raw))
		if err != nil {
			return 0, fmt.Errorf("invalid integer for %s: %w", key, err)
		}
		return n, nil
	}

	legacy, err := strconv.ParseBool(getStr("LEGACY_API_ENABLED", "true"))
	if err != nil {
		return Config{}, errors.New("invalid LEGACY_API_ENABLED")
	}
	matching, err := strconv.ParseBool(getStr("V2_MATCHING_ENABLED", "true"))
	if err != nil {
		return Config{}, errors.New("invalid V2_MATCHING_ENABLED")
	}
	appEnv := strings.ToLower(getStr("APP_ENV", "development"))
	switch appEnv {
	case "development", "test", "production":
	default:
		return Config{}, fmt.Errorf("invalid APP_ENV %q: must be development, test, or production", appEnv)
	}

	tz := getStr("TZ", DefaultTimezone)
	loc, err := time.LoadLocation(tz)
	if err != nil {
		return Config{}, fmt.Errorf("invalid TZ %q: %w", tz, err)
	}

	host := getStr("BACKEND_HOST", "127.0.0.1")
	port, err := getInt("BACKEND_PORT", 8080)
	if err != nil {
		return Config{}, err
	}
	if port < 1 || port > 65535 {
		return Config{}, fmt.Errorf("invalid BACKEND_PORT %d: must be between 1 and 65535", port)
	}

	allowedHosts := parseCSVLower(getStr("ALLOWED_HOSTS", ""))
	if len(allowedHosts) == 0 && appEnv != "production" {
		allowedHosts = []string{
			net.JoinHostPort("127.0.0.1", strconv.Itoa(port)),
			net.JoinHostPort("localhost", strconv.Itoa(port)),
		}
	}

	allowedOrigins := parseCSVLower(getStr("ALLOWED_ORIGINS", ""))
	if origin := getStr("APP_PUBLIC_ORIGIN", ""); origin != "" {
		allowedOrigins = []string{origin}
		allowedHosts = []string{strings.TrimPrefix(strings.TrimPrefix(origin, "https://"), "http://")}
	}
	if len(allowedOrigins) == 0 && appEnv != "production" {
		allowedOrigins = []string{
			"http://" + net.JoinHostPort("127.0.0.1", strconv.Itoa(port)),
			"http://" + net.JoinHostPort("localhost", strconv.Itoa(port)),
		}
	}

	trustedProxies := parseCSVLower(getStr("TRUSTED_PROXIES", ""))
	for _, entry := range trustedProxies {
		if net.ParseIP(entry) == nil {
			if _, _, err := net.ParseCIDR(entry); err != nil {
				return Config{}, fmt.Errorf("invalid TRUSTED_PROXIES entry %q: must be an IP or CIDR", entry)
			}
		}
	}

	defaultLogLevel := "info"
	if appEnv == "development" {
		defaultLogLevel = "debug"
	}
	logLevel := strings.ToLower(getStr("LOG_LEVEL", defaultLogLevel))
	switch logLevel {
	case "debug", "info", "warn", "error":
	default:
		return Config{}, fmt.Errorf("invalid LOG_LEVEL %q: must be debug, info, warn, or error", logLevel)
	}

	mysqlDSN := getStr("MYSQL_DSN", "")
	if mysqlDSN == "" {
		mysqlHost := getStr("MYSQL_HOST", "127.0.0.1")
		mysqlPort := getStr("MYSQL_PORT", "3307")
		mysqlUser := getStr("MYSQL_USER", "jiaoliu")
		mysqlPassword := getStr("MYSQL_PASSWORD", "")
		mysqlDB := getStr("MYSQL_DATABASE", "jiaoliu")
		mysqlDSN = buildMySQLDSN(mysqlUser, mysqlPassword, mysqlHost, mysqlPort, mysqlDB, tz)
	}

	redisAddr := getStr("REDIS_ADDR", "")
	if redisAddr == "" {
		redisHost := getStr("REDIS_HOST", "127.0.0.1")
		redisPort := getStr("REDIS_PORT", "6379")
		redisAddr = net.JoinHostPort(redisHost, redisPort)
	}

	redisDB, err := getInt("REDIS_DB", 0)
	if err != nil {
		return Config{}, err
	}
	if redisDB < 0 {
		return Config{}, fmt.Errorf("invalid REDIS_DB %d: must be >= 0", redisDB)
	}

	jwtTTLMinutes, err := getInt("JWT_ACCESS_TTL_MINUTES", 120)
	if err != nil {
		return Config{}, err
	}
	if jwtTTLMinutes <= 0 {
		return Config{}, fmt.Errorf("invalid JWT_ACCESS_TTL_MINUTES %d: must be > 0", jwtTTLMinutes)
	}

	maxUploadMB, err := getInt("AI_MAX_UPLOAD_MB", 10)
	if err != nil {
		return Config{}, err
	}
	if maxUploadMB < 1 || maxUploadMB > 50 {
		return Config{}, fmt.Errorf("invalid AI_MAX_UPLOAD_MB %d: must be between 1 and 50", maxUploadMB)
	}

	aiLimit, err := getInt("AI_MAX_IN_FLIGHT", 8)
	if err != nil || aiLimit < 1 || aiLimit > 128 {
		return Config{}, errors.New("AI_MAX_IN_FLIGHT must be between 1 and 128")
	}
	aiTimeoutSec, err := getInt("AI_SERVICE_TIMEOUT_SECONDS", 20)
	if err != nil {
		return Config{}, err
	}
	if aiTimeoutSec < 1 || aiTimeoutSec > 60 {
		return Config{}, fmt.Errorf("invalid AI_SERVICE_TIMEOUT_SECONDS %d: must be between 1 and 60", aiTimeoutSec)
	}

	genRateLimit, err := getInt("RATE_LIMIT_GENERATION_PER_MIN", 25)
	if err != nil {
		return Config{}, err
	}
	if genRateLimit < 1 {
		return Config{}, fmt.Errorf("invalid RATE_LIMIT_GENERATION_PER_MIN %d: must be >= 1", genRateLimit)
	}

	authRateLimit, err := getInt("RATE_LIMIT_AUTH_PER_MIN", 30)
	if err != nil {
		return Config{}, err
	}
	if authRateLimit < 1 {
		return Config{}, fmt.Errorf("invalid RATE_LIMIT_AUTH_PER_MIN %d: must be >= 1", authRateLimit)
	}

	quotaTier1, err := getInt("AI_QUOTA_TIER1_DAILY", 3)
	if err != nil {
		return Config{}, err
	}
	if quotaTier1 < 1 {
		return Config{}, fmt.Errorf("invalid AI_QUOTA_TIER1_DAILY %d: must be >= 1", quotaTier1)
	}

	quotaTier2, err := getInt("AI_QUOTA_TIER2_DAILY", 10)
	if err != nil {
		return Config{}, err
	}
	if quotaTier2 < 1 {
		return Config{}, fmt.Errorf("invalid AI_QUOTA_TIER2_DAILY %d: must be >= 1", quotaTier2)
	}

	queryCacheTTLSec, err := getInt("QUERY_CACHE_TTL_SECONDS", 60)
	if err != nil {
		return Config{}, err
	}
	if queryCacheTTLSec < 1 {
		return Config{}, fmt.Errorf("invalid QUERY_CACHE_TTL_SECONDS %d: must be >= 1", queryCacheTTLSec)
	}

	jwtSecret := getStr("JWT_SECRET", "")
	if jwtSecret == "" && appEnv != "production" {
		jwtSecret = "dev-insecure-jwt-secret-change-me"
	}

	supported := subjects.IDs()
	disciplines := parseCSVLower(getStr("V2_DISCIPLINES", strings.Join(supported, ",")))
	for _, id := range disciplines {
		if !slices.Contains(supported, id) {
			return Config{}, errors.New("unregistered V2_DISCIPLINES entry")
		}
	}
	if len(disciplines) == 0 {
		return Config{}, errors.New("V2_DISCIPLINES requires at least one discipline")
	}
	resultAddr := getStr("RESULT_REDIS_ADDR", "")
	resultPassword := getStr("RESULT_REDIS_PASSWORD", "")
	if resultAddr != "" {
		host, port, err := net.SplitHostPort(resultAddr)
		n, portError := strconv.Atoi(port)
		if err != nil || host == "" || portError != nil || n < 1 || n > 65535 || resultAddr == redisAddr {
			return Config{}, errors.New("RESULT_REDIS_ADDR must identify a separate host:port")
		}
		if appEnv == "production" && isInsecureSecretPlaceholder(resultPassword) {
			return Config{}, errors.New("RESULT_REDIS_PASSWORD required for separate result cache")
		}
	} else if resultPassword != "" {
		return Config{}, errors.New("RESULT_REDIS_PASSWORD requires RESULT_REDIS_ADDR")
	}
	cfg := Config{
		ResultRedis:      RedisConfig{TLS: getStr("REDIS_TLS", "") == "true", Addr: resultAddr, Password: resultPassword},
		AppEnv:           appEnv,
		DisableLegacyAPI: !legacy,
		DisableMatching:  !matching,
		V2Disciplines:    disciplines,
		Timezone:         tz,
		Location:         loc,
		Server: ServerConfig{
			Host:              host,
			Port:              port,
			ReadHeaderTimeout: 10 * time.Second,
			ReadTimeout:       30 * time.Second,
			WriteTimeout:      120 * time.Second,
			IdleTimeout:       60 * time.Second,
			ShutdownTimeout:   10 * time.Second,
		},
		Security: SecurityConfig{
			AllowedHosts:     allowedHosts,
			AllowedOrigins:   allowedOrigins,
			TrustedProxies:   trustedProxies,
			MaxJSONBodyBytes: DefaultMaxJSONBodyBytes,
		},
		RateLimit: RateLimitConfig{
			GenerationPerMin: genRateLimit,
			AuthPerMin:       authRateLimit,
		},
		Quota: QuotaConfig{
			Tier1Daily: quotaTier1,
			Tier2Daily: quotaTier2,
		},
		Cache: CacheConfig{
			QueryTTL: time.Duration(queryCacheTTLSec) * time.Second,
		},
		Log: LogConfig{
			Level: logLevel,
		},
		MySQL: MySQLConfig{
			DSN: mysqlDSN,
		},
		Redis: RedisConfig{
			TLS:      getStr("REDIS_TLS", "") == "true",
			Addr:     redisAddr,
			Password: getStr("REDIS_PASSWORD", ""),
			DB:       redisDB,
		},
		JWT: JWTConfig{
			Secret:    jwtSecret,
			Issuer:    getStr("JWT_ISSUER", "jiaoliu-backend"),
			AccessTTL: time.Duration(jwtTTLMinutes) * time.Minute,
		},
		AI: AIConfig{
			MaxInFlight:   aiLimit,
			ServiceURL:    getStr("AI_SERVICE_URL", "http://127.0.0.1:8000"),
			InternalToken: getStr("INTERNAL_API_TOKEN", ""),
			MaxUploadMB:   maxUploadMB,
			Timeout:       time.Duration(aiTimeoutSec) * time.Second,
		},
	}

	if err := cfg.validate(); err != nil {
		return Config{}, err
	}
	return cfg, nil
}

func (c Config) validate() error {
	for _, proxy := range c.Security.TrustedProxies {
		if net.ParseIP(proxy) != nil {
			continue
		}
		_, network, err := net.ParseCIDR(proxy)
		if err != nil {
			return errors.New("invalid TRUSTED_PROXIES address")
		}
		prefix, bits := network.Mask.Size()
		if c.AppEnv == "production" && prefix != bits {
			return errors.New("production TRUSTED_PROXIES must identify individual gateway addresses")
		}
	}
	if c.AppEnv == "production" {
		for _, origin := range c.Security.AllowedOrigins {
			u, err := url.Parse(origin)
			if err != nil || u.Scheme != "https" || u.Hostname() == "" || strings.Contains(u.Host, "*") || origin != "https://"+u.Host {
				return errors.New("production ALLOWED_ORIGINS requires exact HTTPS origins")
			}
		}

		if isInsecureSecretPlaceholder(c.JWT.Secret) || len(strings.TrimSpace(c.JWT.Secret)) < 32 {
			return errors.New("JWT_SECRET must be a strong non-placeholder secret (>= 32 chars) when APP_ENV=production")
		}
		if strings.TrimSpace(c.MySQL.DSN) == "" || hasInsecureDSNPassword(c.MySQL.DSN) {
			return errors.New("MYSQL_DSN with a non-placeholder password is required when APP_ENV=production")
		}
		if isInsecureSecretPlaceholder(c.Redis.Password) {
			return errors.New("REDIS_PASSWORD must be a non-placeholder secret when APP_ENV=production")
		}
		if len(c.Security.AllowedHosts) == 0 {
			return errors.New("ALLOWED_HOSTS is required when APP_ENV=production")
		}
		if len(c.Security.AllowedOrigins) == 0 {
			return errors.New("ALLOWED_ORIGINS is required when APP_ENV=production")
		}
		if strings.TrimSpace(c.AI.ServiceURL) != "" {
			if isInsecureSecretPlaceholder(c.AI.InternalToken) || len(strings.TrimSpace(c.AI.InternalToken)) < 16 {
				return errors.New("INTERNAL_API_TOKEN must be a strong non-placeholder token (>= 16 chars) when APP_ENV=production")
			}
		}
	}
	return nil
}

func isInsecureSecretPlaceholder(raw string) bool {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return true
	}
	lower := strings.ToLower(trimmed)
	for _, marker := range []string{"change-me", "replace-with", "dev-insecure"} {
		if strings.Contains(lower, marker) {
			return true
		}
	}
	switch lower {
	case "dev-redis-password", "mock-password", "password", "secret":
		return true
	}
	return false
}

func hasInsecureDSNPassword(dsn string) bool {
	parsed, err := mysql.ParseDSN(dsn)
	return err != nil || isInsecureSecretPlaceholder(parsed.Passwd)
}

func parseCSVLower(raw string) []string {
	if strings.TrimSpace(raw) == "" {
		return nil
	}
	parts := strings.Split(raw, ",")
	out := make([]string, 0, len(parts))
	seen := make(map[string]struct{}, len(parts))
	for _, part := range parts {
		item := strings.ToLower(strings.TrimSpace(part))
		if item == "" {
			continue
		}
		if _, exists := seen[item]; !exists {
			seen[item] = struct{}{}
			out = append(out, item)
		}
	}
	return out
}

func buildMySQLDSN(user, password, host, port, database, tz string) string {
	params := url.Values{}
	params.Set("charset", "utf8mb4")
	params.Set("parseTime", "true")
	params.Set("loc", tz)
	params.Set("time_zone", "'+08:00'")

	auth := user
	if password != "" {
		auth = user + ":" + password
	}
	return fmt.Sprintf("%s@tcp(%s)/%s?%s", auth, net.JoinHostPort(host, port), database, params.Encode())
}

// NewLogger creates a structured zap logger configured for the current environment
// and timezone with unified JSON field keys (ts, level, msg, caller) across all services.
func NewLogger(cfg Config) (*zap.Logger, error) {
	zapCfg := zap.NewProductionConfig()
	if cfg.AppEnv != "production" {
		zapCfg.Development = true
		zapCfg.Sampling = nil
	}

	level, err := zapcore.ParseLevel(cfg.Log.Level)
	if err != nil {
		return nil, fmt.Errorf("parse log level %q: %w", cfg.Log.Level, err)
	}
	zapCfg.Level = zap.NewAtomicLevelAt(level)

	loc := cfg.Location
	if loc == nil {
		loc = time.UTC
	}
	zapCfg.EncoderConfig.TimeKey = "ts"
	zapCfg.EncoderConfig.LevelKey = "level"
	zapCfg.EncoderConfig.MessageKey = "msg"
	zapCfg.EncoderConfig.CallerKey = "caller"
	zapCfg.EncoderConfig.EncodeLevel = zapcore.LowercaseLevelEncoder
	zapCfg.EncoderConfig.EncodeTime = func(t time.Time, enc zapcore.PrimitiveArrayEncoder) {
		enc.AppendString(t.In(loc).Format(time.RFC3339Nano))
	}

	return zapCfg.Build()
}
