package repository

import (
	"context"
	"errors"
	"fmt"
	"time"

	mysqldriver "github.com/go-sql-driver/mysql"
	"go.uber.org/zap"
	"gorm.io/driver/mysql"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
)

const (
	defaultMaxOpenConns    = 25
	defaultMaxIdleConns    = 10
	defaultConnMaxLifetime = 30 * time.Minute
	defaultConnMaxIdleTime = 5 * time.Minute
	defaultPingTimeout     = 5 * time.Second
)

// NormalizeMySQLDSN parses a MySQL DSN and enforces UTF-8mb4, parseTime=true,
// Asia/Shanghai time parsing, and session time_zone='+08:00' so Go timestamps
// stay aligned with database/schema.sql.
func NormalizeMySQLDSN(rawDSN string, loc *time.Location) (string, error) {
	parsed, err := mysqldriver.ParseDSN(rawDSN)
	if err != nil {
		return "", fmt.Errorf("parse mysql dsn: %w", err)
	}
	if loc == nil {
		loc, err = time.LoadLocation(config.DefaultTimezone)
		if err != nil {
			return "", fmt.Errorf("load default timezone: %w", err)
		}
	}

	parsed.ParseTime = true
	parsed.Loc = loc
	if parsed.Params == nil {
		parsed.Params = make(map[string]string)
	}
	if _, ok := parsed.Params["charset"]; !ok {
		parsed.Params["charset"] = "utf8mb4"
	}
	if _, ok := parsed.Params["time_zone"]; !ok {
		parsed.Params["time_zone"] = "'+08:00'"
	}
	return parsed.FormatDSN(), nil
}

// OpenMySQL initializes a GORM MySQL connection pool and verifies connectivity
// with a bounded PingContext.
func OpenMySQL(ctx context.Context, cfg config.Config, log *zap.Logger) (*gorm.DB, error) {
	dsn, err := NormalizeMySQLDSN(cfg.MySQL.DSN, cfg.Location)
	if err != nil {
		return nil, err
	}

	gormLogMode := gormlogger.Warn
	if cfg.AppEnv == "production" {
		gormLogMode = gormlogger.Error
	} else if cfg.AppEnv == "test" {
		gormLogMode = gormlogger.Silent
	}

	db, err := gorm.Open(mysql.Open(dsn), &gorm.Config{
		SkipDefaultTransaction: true,
		PrepareStmt:            true,
		Logger:                 gormlogger.Default.LogMode(gormLogMode),
		NowFunc: func() time.Time {
			if cfg.Location != nil {
				return time.Now().In(cfg.Location)
			}
			return time.Now()
		},
	})
	if err != nil {
		return nil, fmt.Errorf("open mysql connection: %w", err)
	}

	sqlDB, err := db.DB()
	if err != nil {
		return nil, fmt.Errorf("extract sql.DB: %w", err)
	}
	sqlDB.SetMaxOpenConns(defaultMaxOpenConns)
	sqlDB.SetMaxIdleConns(defaultMaxIdleConns)
	sqlDB.SetConnMaxLifetime(defaultConnMaxLifetime)
	sqlDB.SetConnMaxIdleTime(defaultConnMaxIdleTime)

	pingCtx, cancel := context.WithTimeout(ctx, defaultPingTimeout)
	defer cancel()
	if err := sqlDB.PingContext(pingCtx); err != nil {
		_ = sqlDB.Close()
		return nil, fmt.Errorf("ping mysql: %w", err)
	}

	if log != nil {
		log.Info("connected to mysql",
			zap.Int("max_open_conns", defaultMaxOpenConns),
			zap.Int("max_idle_conns", defaultMaxIdleConns),
		)
	}
	return db, nil
}

// PingMySQL returns a readiness CheckFunc verifying MySQL connectivity.
func PingMySQL(db *gorm.DB) func(ctx context.Context) error {
	return func(ctx context.Context) error {
		if db == nil {
			return errors.New("mysql db is nil")
		}
		sqlDB, err := db.DB()
		if err != nil {
			return err
		}
		return sqlDB.PingContext(ctx)
	}
}

// CloseMySQL cleanly closes the underlying SQL connection pool.
func CloseMySQL(db *gorm.DB) error {
	if db == nil {
		return nil
	}
	sqlDB, err := db.DB()
	if err != nil {
		return err
	}
	return sqlDB.Close()
}
