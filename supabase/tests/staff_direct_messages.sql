begin;
insert into auth.users (id) values
 ('11000000-0000-4000-8000-000000000001'),
 ('11000000-0000-4000-8000-000000000002'),
 ('11000000-0000-4000-8000-000000000003'),
 ('11000000-0000-4000-8000-000000000004');
insert into public.organizations (id, name, slug, created_by) values
 ('12000000-0000-4000-8000-000000000001','Test one','message-test-one','11000000-0000-4000-8000-000000000001'),
 ('12000000-0000-4000-8000-000000000002','Test two','message-test-two','11000000-0000-4000-8000-000000000004');
insert into public.organization_members (organization_id, user_id, role) values
 ('12000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000001','operator'),
 ('12000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000002','operator'),
 ('12000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000003','manager'),
 ('12000000-0000-4000-8000-000000000002','11000000-0000-4000-8000-000000000004','owner');
do $$
begin
  if has_function_privilege('authenticated', 'public.dang_send_staff_dm(uuid,uuid,uuid,uuid,text)', 'execute')
      or has_function_privilege('anon', 'public.dang_list_staff_dm(uuid,uuid,uuid,integer,uuid)', 'execute')
      or has_table_privilege('authenticated', 'dang_messaging.direct_messages', 'select')
      or has_table_privilege('service_role', 'dang_messaging.direct_messages', 'select') then
    raise exception 'Direct access must be denied';
  end if;
end $$;
set local role service_role;
do $$
declare
 org uuid := '12000000-0000-4000-8000-000000000001';
 alice uuid := '11000000-0000-4000-8000-000000000001';
 bob uuid := '11000000-0000-4000-8000-000000000002';
 manager uuid := '11000000-0000-4000-8000-000000000003';
 outsider uuid := '11000000-0000-4000-8000-000000000004';
 req uuid := '13000000-0000-4000-8000-000000000001';
 msg jsonb;
begin
 msg := public.dang_send_staff_dm(org,alice,bob,req,'سلام');
 if msg <> public.dang_send_staff_dm(org,alice,bob,req,'سلام') then raise exception 'Replay changed'; end if;
 if jsonb_array_length(public.dang_list_staff_dm(org,bob,alice,25,null)) <> 1 then raise exception 'Missing recipient delivery'; end if;
 if public.dang_list_staff_dm(org,manager,null,25,null) <> '[]'::jsonb then raise exception 'Manager saw a private pair'; end if;
 if (public.dang_staff_dm_inbox(org,bob,25,null)->>'unread_count')::int <> 1 then raise exception 'Unread not counted'; end if;
 if jsonb_array_length(public.dang_staff_dm_inbox(org,bob,25,null)->'contacts') <> 2 then raise exception 'Wrong directory'; end if;
 if public.dang_acknowledge_staff_dm(org,alice,(msg->>'id')::uuid) then raise exception 'Sender marked recipient message read'; end if;
 if public.dang_acknowledge_staff_dm(org,manager,(msg->>'id')::uuid) then raise exception 'Manager marked unrelated message'; end if;
 if not public.dang_acknowledge_staff_dm(org,bob,(msg->>'id')::uuid) then raise exception 'Recipient could not acknowledge'; end if;
 if (public.dang_staff_dm_inbox(org,bob,25,null)->>'unread_count')::int <> 0 then raise exception 'Unread not cleared'; end if;
 if (public.dang_list_staff_dm(org,bob,alice,25,null)->0->>'read_at') is null then raise exception 'Read timestamp not persisted'; end if;

 if public.dang_list_staff_dm(org,bob,alice,25,(msg->>'id')::uuid) <> '[]'::jsonb then raise exception 'Pagination replayed row'; end if;
 begin
   perform public.dang_send_staff_dm(org,alice,outsider,gen_random_uuid(),'deny');
   raise exception 'Cross-organization send accepted';
 exception when insufficient_privilege then null; end;
 begin
   perform public.dang_send_staff_dm(org,alice,bob,req,'changed');
   raise exception 'Reused idempotency key accepted';
 exception when unique_violation then null; end;
 begin
   perform public.dang_list_staff_dm(org,manager,null,25,(msg->>'id')::uuid);
   raise exception 'Unrelated cursor accepted';
 exception when invalid_parameter_value then null; end;
end $$;
reset role;
rollback;
