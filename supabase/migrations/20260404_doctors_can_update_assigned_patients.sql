alter table if exists public.patients enable row level security;

drop policy if exists "Allow doctors to update their patients" on public.patients;
drop policy if exists "Doctors can update their assigned patients" on public.patients;
drop policy if exists "Allow update for assigned doctors" on public.patients;

create policy "Allow doctors to update their patients"
on public.patients
for update
to authenticated
using (primary_doctor_id = auth.uid())
with check (primary_doctor_id = auth.uid());
