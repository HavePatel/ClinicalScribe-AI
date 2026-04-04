alter table if exists public.visits enable row level security;

drop policy if exists "Allow doctors to update own visits" on public.visits;
drop policy if exists "Allow update" on public.visits;

create policy "Allow update"
on public.visits
for update
to authenticated
using (doctor_id = auth.uid())
with check (doctor_id = auth.uid());
