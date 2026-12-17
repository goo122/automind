-- 初始化 AutoMind 最小权限数据库角色（M0 底座）
-- 注意：生产环境请通过密钥管理系统轮换并注入高熵密码

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'automind_api') THEN
        CREATE ROLE automind_api
            LOGIN
            PASSWORD 'automind_api_dev_pwd'
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOREPLICATION
            NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'automind_worker') THEN
        CREATE ROLE automind_worker
            LOGIN
            PASSWORD 'automind_worker_dev_pwd'
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOREPLICATION
            NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'automind_analytics_ro') THEN
        CREATE ROLE automind_analytics_ro
            LOGIN
            PASSWORD 'automind_analytics_ro_dev_pwd'
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOREPLICATION
            NOBYPASSRLS;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE automind TO automind_api, automind_worker, automind_analytics_ro;
GRANT USAGE ON SCHEMA public TO automind_api, automind_worker, automind_analytics_ro;

-- 仅授予后续由 automind_migrator 创建的表/序列的 DML 权限，禁止 DDL 与绕过 RLS
ALTER DEFAULT PRIVILEGES FOR ROLE automind_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO automind_api, automind_worker;

ALTER DEFAULT PRIVILEGES FOR ROLE automind_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO automind_api, automind_worker;
