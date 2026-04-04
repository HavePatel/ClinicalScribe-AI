create or replace function public.append_visit_transcript(
  p_visit_id uuid,
  p_payload jsonb
)
returns jsonb
language sql
security definer
set search_path = public
as $$
  update public.visits
  set transcript = coalesce(transcript, '[]'::jsonb) || coalesce(p_payload, '[]'::jsonb),
      updated_at = timezone('utc', now())
  where id = p_visit_id
  returning transcript;
$$;

grant execute on function public.append_visit_transcript(uuid, jsonb) to service_role;
