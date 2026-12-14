\set ON_ERROR_STOP on

DO $$ BEGIN
  CREATE ROLE creditshield_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
  CREATE ROLE creditshield_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Reassert security attributes on pre-existing roles; CREATE ROLE's duplicate
-- handler alone would preserve unsafe SUPERUSER/BYPASSRLS/LOGIN flags.
DO $$ BEGIN
  CREATE ROLE creditshield_migrator NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Fail closed if an existing application role is attached to any unexpected
-- role. Check both directions: API logins must not gain external privileges,
-- and external principals must not inherit an application role. Also reject
-- ADMIN or altered INHERIT/SET membership options on the three expected edges.
DO $$
DECLARE
  unexpected_membership text;
BEGIN
  SELECT format(
    '%s -> %s (admin=%s, inherit=%s, set=%s)',
    member.rolname,
    granted.rolname,
    membership.admin_option,
    membership.inherit_option,
    membership.set_option
  )
  INTO unexpected_membership
  FROM pg_auth_members AS membership
  JOIN pg_roles AS member ON member.oid = membership.member
  JOIN pg_roles AS granted ON granted.oid = membership.roleid
  WHERE (
    member.rolname = ANY (ARRAY[
      'creditshield_api', 'creditshield_worker', 'creditshield_migrator',
      'creditshield_api_login', 'creditshield_worker_login', 'creditshield_migrator_login'
    ])
    OR granted.rolname = ANY (ARRAY[
      'creditshield_api', 'creditshield_worker', 'creditshield_migrator',
      'creditshield_api_login', 'creditshield_worker_login', 'creditshield_migrator_login'
    ])
  )
  AND NOT (
    member.rolname = 'creditshield_api_login'
    AND granted.rolname = 'creditshield_api'
    AND NOT membership.admin_option
    AND NOT membership.inherit_option
    AND membership.set_option
  )
  AND NOT (
    member.rolname = 'creditshield_worker_login'
    AND granted.rolname = 'creditshield_worker'
    AND NOT membership.admin_option
    AND NOT membership.inherit_option
    AND membership.set_option
  )
  AND NOT (
    member.rolname = 'creditshield_migrator_login'
    AND granted.rolname = 'creditshield_migrator'
    AND NOT membership.admin_option
    AND NOT membership.inherit_option
    AND membership.set_option
  )
  LIMIT 1;

  IF unexpected_membership IS NOT NULL THEN
    RAISE EXCEPTION 'unexpected PostgreSQL application-role membership: %',
      unexpected_membership
      USING ERRCODE = '42501';
  END IF;
END $$;

ALTER ROLE creditshield_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE creditshield_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE creditshield_migrator NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
REVOKE creditshield_worker, creditshield_migrator FROM creditshield_api;
REVOKE creditshield_api, creditshield_migrator FROM creditshield_worker;
REVOKE creditshield_api, creditshield_worker FROM creditshield_migrator;

SELECT format('CREATE ROLE creditshield_api_login LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'api_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'creditshield_api_login') \gexec
SELECT format('CREATE ROLE creditshield_worker_login LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'worker_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'creditshield_worker_login') \gexec
SELECT format('CREATE ROLE creditshield_migrator_login LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'migration_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'creditshield_migrator_login') \gexec

ALTER ROLE creditshield_api_login NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE creditshield_worker_login NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE creditshield_migrator_login NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE creditshield_api_login PASSWORD :'api_password';
ALTER ROLE creditshield_worker_login PASSWORD :'worker_password';
ALTER ROLE creditshield_migrator_login PASSWORD :'migration_password';
REVOKE creditshield_worker, creditshield_migrator FROM creditshield_api_login;
REVOKE creditshield_api, creditshield_migrator FROM creditshield_worker_login;
REVOKE creditshield_api, creditshield_worker FROM creditshield_migrator_login;
GRANT creditshield_api TO creditshield_api_login WITH INHERIT FALSE, SET TRUE;
GRANT creditshield_worker TO creditshield_worker_login WITH INHERIT FALSE, SET TRUE;
GRANT creditshield_migrator TO creditshield_migrator_login WITH INHERIT FALSE, SET TRUE;
SELECT format('GRANT CONNECT ON DATABASE %I TO creditshield_api, creditshield_worker, creditshield_migrator', current_database()) \gexec
SELECT format('GRANT CREATE ON DATABASE %I TO creditshield_migrator', current_database()) \gexec
GRANT USAGE, CREATE ON SCHEMA public TO creditshield_migrator;
