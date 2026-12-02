-- Run the board-generated copy in the intended Supabase project's SQL Editor.
begin;
create schema if not exists sfcc_jobboard_private;
revoke all on schema sfcc_jobboard_private from public, anon, authenticated;
create table if not exists sfcc_jobboard_private.tracker (
  singleton boolean primary key default true check (singleton),
  verifier text not null check (verifier ~ '^[0-9a-f]{64}$'),
  version bigint not null default 0,
  box jsonb
);
alter table sfcc_jobboard_private.tracker enable row level security;
revoke all on sfcc_jobboard_private.tracker from public, anon, authenticated;

insert into sfcc_jobboard_private.tracker (verifier) values ('__SFCC_VERIFIER__')
on conflict (singleton) do nothing;

-- The Data API role can access the single row only while this request holds its proof.
grant usage on schema sfcc_jobboard_private to anon;
grant select on sfcc_jobboard_private.tracker to anon;
grant update (version, box) on sfcc_jobboard_private.tracker to anon;
drop policy if exists board_password on sfcc_jobboard_private.tracker;
create policy board_password on sfcc_jobboard_private.tracker to anon
using (verifier = encode(sha256(convert_to(current_setting('sfcc_jobboard.proof', true), 'UTF8')), 'hex'))
with check (verifier = encode(sha256(convert_to(current_setting('sfcc_jobboard.proof', true), 'UTF8')), 'hex'));

create or replace function public.sfcc_tracker_sync(
  proof text, expected_version bigint default null, payload jsonb default null
) returns jsonb
language plpgsql security invoker set search_path = ''
as $$
declare
  state sfcc_jobboard_private.tracker%rowtype;
  accepted boolean := false;
begin
  if proof is null or length(proof) <> 43 then
    raise insufficient_privilege using message = 'Tracker access denied';
  end if;
  perform set_config('sfcc_jobboard.proof', proof, true);
  select * into state from sfcc_jobboard_private.tracker
   where singleton and verifier = encode(sha256(convert_to(proof, 'UTF8')), 'hex');
  if not found then
    raise insufficient_privilege using message = 'Tracker access denied';
  end if;
  if payload is not null then
    if expected_version is null or jsonb_typeof(payload) <> 'object'
       or (payload->>'format') is distinct from 'sfcc-private-tracker-v1'
       or jsonb_typeof(payload->'iv') is distinct from 'string'
       or jsonb_typeof(payload->'data') is distinct from 'string'
       or octet_length(payload::text) > 8000000 then
      raise exception 'Invalid encrypted tracker';
    end if;
    update sfcc_jobboard_private.tracker
       set version = version + 1, box = payload
     where singleton and version = expected_version
     returning * into state;
    accepted := found;
    if not accepted then
      select * into strict state from sfcc_jobboard_private.tracker where singleton;
    end if;
  end if;
  perform set_config('sfcc_jobboard.proof', '', true);
  return jsonb_build_object('version', state.version, 'box', state.box, 'accepted', accepted);
end;
$$;
revoke all on function public.sfcc_tracker_sync(text, bigint, jsonb) from public, anon, authenticated;
grant execute on function public.sfcc_tracker_sync(text, bigint, jsonb) to anon;
notify pgrst, 'reload schema';
commit;
