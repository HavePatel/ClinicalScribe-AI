alter table public.patients
  add column if not exists age integer,
  add column if not exists gender text,
  add column if not exists blood_type text,
  add column if not exists phone text;
