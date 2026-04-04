alter table public.doctors
  add column if not exists hospital_name text,
  add column if not exists medical_specialty text;
