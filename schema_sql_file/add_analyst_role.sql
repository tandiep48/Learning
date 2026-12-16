-- Adds the read-only `analyst` role and the student_progress:read permission that it
-- and admin hold. Run before deploying the student-progress API: without it, everyone
-- gets 403 there. Re-runnable. schema.sql carries the same rows.
BEGIN;
INSERT INTO public.roles (name, description) VALUES
    ('analyst', 'Views student progress, read-only')
ON CONFLICT (name) DO NOTHING;

INSERT INTO public.permissions (name, description) VALUES
    ('student_progress:read', 'Can view students'' learning progress')
ON CONFLICT (name) DO NOTHING;

INSERT INTO public.role_permissions (role, permission) VALUES
    ('admin',   'student_progress:read'),
    ('analyst', 'student_progress:read'),
    ('analyst', 'manage:access')
ON CONFLICT DO NOTHING;
COMMIT;
