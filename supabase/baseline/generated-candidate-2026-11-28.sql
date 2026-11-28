-- DANG generated schema baseline candidate
-- Generated from read-only catalog snapshot captured 2026-11-28.
-- NOT a historical migration and NOT approved for direct production application.
-- Requires Supabase-managed roles, auth schema/auth.users/auth.uid(), and listed extensions.
-- Default privileges are intentionally NOT replayed; review them separately before restore.
-- Function ACLs and table grants below reflect observed explicit grants only.

CREATE EXTENSION IF NOT EXISTS "pgcrypto" WITH SCHEMA "extensions";
CREATE EXTENSION IF NOT EXISTS "uuid-ossp" WITH SCHEMA "extensions";
CREATE EXTENSION IF NOT EXISTS "vector" WITH SCHEMA "extensions";

CREATE SCHEMA IF NOT EXISTS private;
CREATE SEQUENCE IF NOT EXISTS public.audit_events_id_seq AS bigint INCREMENT BY 1 MINVALUE 1 MAXVALUE 9223372036854776000 START WITH 1 CACHE 1 NO CYCLE;

CREATE TABLE IF NOT EXISTS "public"."agent_runs" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "agent_id" uuid,
  "user_id" uuid,
  "request_id" text NOT NULL,
  "status" text DEFAULT 'queued'::text NOT NULL,
  "request_summary" text,
  "result_summary" text,
  "model_provider" text,
  "model_name" text,
  "input_tokens" integer,
  "output_tokens" integer,
  "latency_ms" integer,
  "error_code" text,
  "metadata" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "finished_at" timestamp with time zone
);
CREATE TABLE IF NOT EXISTS "public"."agents" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "name" text NOT NULL,
  "slug" text NOT NULL,
  "description" text,
  "instructions" text DEFAULT ''::text NOT NULL,
  "model_provider" text DEFAULT 'managed'::text NOT NULL,
  "model_name" text DEFAULT 'default'::text NOT NULL,
  "config" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "is_enabled" boolean DEFAULT false NOT NULL,
  "created_by" uuid,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."audit_events" (
  "id" bigint GENERATED ALWAYS AS IDENTITY NOT NULL,
  "organization_id" uuid NOT NULL,
  "actor_user_id" uuid,
  "event_type" text NOT NULL,
  "target_type" text,
  "target_id" text,
  "outcome" text DEFAULT 'success'::text NOT NULL,
  "trace_id" text,
  "details" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."conversations" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "user_id" uuid NOT NULL,
  "title" text DEFAULT 'New conversation'::text NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL,
  "organization_id" uuid,
  "agent_id" uuid
);
CREATE TABLE IF NOT EXISTS "public"."departments" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "name" text NOT NULL,
  "slug" text NOT NULL,
  "description" text,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."knowledge_chunks" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "document_id" uuid NOT NULL,
  "chunk_index" integer NOT NULL,
  "content" text NOT NULL,
  "embedding" vector(1024),
  "token_count" integer,
  "metadata" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."knowledge_documents" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "agent_id" uuid,
  "title" text NOT NULL,
  "source_type" text DEFAULT 'text'::text NOT NULL,
  "source_uri" text,
  "content_hash" text,
  "status" text DEFAULT 'pending'::text NOT NULL,
  "metadata" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_by" uuid,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."messages" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "conversation_id" uuid NOT NULL,
  "user_id" uuid NOT NULL,
  "role" text NOT NULL,
  "content" text NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."organization_members" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "user_id" uuid NOT NULL,
  "role" text DEFAULT 'viewer'::text NOT NULL,
  "status" text DEFAULT 'active'::text NOT NULL,
  "joined_at" timestamp with time zone DEFAULT now() NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "department_id" uuid
);
CREATE TABLE IF NOT EXISTS "public"."organizations" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "name" text NOT NULL,
  "slug" text NOT NULL,
  "status" text DEFAULT 'active'::text NOT NULL,
  "default_locale" text DEFAULT 'fa'::text NOT NULL,
  "timezone" text DEFAULT 'Asia/Tehran'::text NOT NULL,
  "settings" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_by" uuid NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."profiles" (
  "id" uuid NOT NULL,
  "display_name" text,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."tool_registry" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "tool_key" text NOT NULL,
  "display_name" text NOT NULL,
  "description" text,
  "is_enabled" boolean DEFAULT false NOT NULL,
  "risk_level" text DEFAULT 'low'::text NOT NULL,
  "required_roles" text[] DEFAULT ARRAY['owner'::text, 'admin'::text] NOT NULL,
  "config" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL,
  "secret_ref" text
);
CREATE TABLE IF NOT EXISTS "public"."user_settings" (
  "user_id" uuid NOT NULL,
  "settings" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."workflow_registry" (
  "id" uuid DEFAULT gen_random_uuid() NOT NULL,
  "organization_id" uuid NOT NULL,
  "workflow_key" text NOT NULL,
  "display_name" text NOT NULL,
  "n8n_workflow_id" text,
  "description" text,
  "is_enabled" boolean DEFAULT false NOT NULL,
  "risk_level" text DEFAULT 'low'::text NOT NULL,
  "required_roles" text[] DEFAULT ARRAY['owner'::text, 'admin'::text] NOT NULL,
  "config" jsonb DEFAULT '{}'::jsonb NOT NULL,
  "created_at" timestamp with time zone DEFAULT now() NOT NULL,
  "updated_at" timestamp with time zone DEFAULT now() NOT NULL,
  "credential_ref" text
);

COMMENT ON TABLE "public"."agents" IS 'Organization-scoped configurable text AI agents';
COMMENT ON TABLE "public"."audit_events" IS 'Append-only audit event store; writes reserved for trusted server components';
COMMENT ON TABLE "public"."knowledge_chunks" IS 'Chunked organization knowledge with optional pgvector embeddings';
COMMENT ON TABLE "public"."knowledge_documents" IS 'Organization knowledge source metadata for RAG ingestion';
COMMENT ON TABLE "public"."organization_members" IS 'DANG organization membership and RBAC roles';
COMMENT ON TABLE "public"."organizations" IS 'DANG tenant organizations';
COMMENT ON TABLE "public"."tool_registry" IS 'Organization-approved tool allowlist';
COMMENT ON TABLE "public"."workflow_registry" IS 'Organization-approved n8n workflow allowlist';

-- Constraints: applied after all tables exist.
ALTER TABLE "public"."agent_runs" ADD CONSTRAINT "agent_runs_org_agent_fk" FOREIGN KEY (organization_id, agent_id) REFERENCES agents(organization_id, id) ON DELETE SET NULL (agent_id);
ALTER TABLE "public"."agent_runs" ADD CONSTRAINT "agent_runs_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."agent_runs" ADD CONSTRAINT "agent_runs_organization_id_request_id_key" UNIQUE (organization_id, request_id);
ALTER TABLE "public"."agent_runs" ADD CONSTRAINT "agent_runs_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."agent_runs" ADD CONSTRAINT "agent_runs_status_check" CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'succeeded'::text, 'blocked'::text, 'failed'::text, 'cancelled'::text])));
ALTER TABLE "public"."agent_runs" ADD CONSTRAINT "agent_runs_user_id_fkey" FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE SET NULL;
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_created_by_fkey" FOREIGN KEY (created_by) REFERENCES auth.users(id) ON DELETE SET NULL;
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_model_provider_check" CHECK ((model_provider = ANY (ARRAY['managed'::text, 'openai-compatible'::text, 'ollama'::text, 'gemini'::text, 'custom'::text])));
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_name_check" CHECK (((length(btrim(name)) >= 2) AND (length(btrim(name)) <= 120)));
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_organization_id_id_key" UNIQUE (organization_id, id);
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_organization_id_slug_key" UNIQUE (organization_id, slug);
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."agents" ADD CONSTRAINT "agents_slug_check" CHECK ((slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'::text));
ALTER TABLE "public"."audit_events" ADD CONSTRAINT "audit_events_actor_user_id_fkey" FOREIGN KEY (actor_user_id) REFERENCES auth.users(id) ON DELETE SET NULL;
ALTER TABLE "public"."audit_events" ADD CONSTRAINT "audit_events_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."audit_events" ADD CONSTRAINT "audit_events_outcome_check" CHECK ((outcome = ANY (ARRAY['success'::text, 'denied'::text, 'failure'::text])));
ALTER TABLE "public"."audit_events" ADD CONSTRAINT "audit_events_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."conversations" ADD CONSTRAINT "conversations_id_user_id_key" UNIQUE (id, user_id);
ALTER TABLE "public"."conversations" ADD CONSTRAINT "conversations_org_agent_fk" FOREIGN KEY (organization_id, agent_id) REFERENCES agents(organization_id, id) ON DELETE SET NULL (agent_id);
ALTER TABLE "public"."conversations" ADD CONSTRAINT "conversations_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE SET NULL;
ALTER TABLE "public"."conversations" ADD CONSTRAINT "conversations_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."conversations" ADD CONSTRAINT "conversations_user_id_fkey" FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;
ALTER TABLE "public"."departments" ADD CONSTRAINT "departments_name_check" CHECK (((length(btrim(name)) >= 1) AND (length(btrim(name)) <= 100)));
ALTER TABLE "public"."departments" ADD CONSTRAINT "departments_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."departments" ADD CONSTRAINT "departments_organization_id_id_key" UNIQUE (organization_id, id);
ALTER TABLE "public"."departments" ADD CONSTRAINT "departments_organization_id_slug_key" UNIQUE (organization_id, slug);
ALTER TABLE "public"."departments" ADD CONSTRAINT "departments_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."departments" ADD CONSTRAINT "departments_slug_check" CHECK ((slug ~ '^[a-z0-9][a-z0-9-]{0,62}$'::text));
ALTER TABLE "public"."knowledge_chunks" ADD CONSTRAINT "knowledge_chunks_chunk_index_check" CHECK ((chunk_index >= 0));
ALTER TABLE "public"."knowledge_chunks" ADD CONSTRAINT "knowledge_chunks_document_id_chunk_index_key" UNIQUE (document_id, chunk_index);
ALTER TABLE "public"."knowledge_chunks" ADD CONSTRAINT "knowledge_chunks_org_document_fk" FOREIGN KEY (organization_id, document_id) REFERENCES knowledge_documents(organization_id, id) ON DELETE CASCADE;
ALTER TABLE "public"."knowledge_chunks" ADD CONSTRAINT "knowledge_chunks_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."knowledge_chunks" ADD CONSTRAINT "knowledge_chunks_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."knowledge_chunks" ADD CONSTRAINT "knowledge_chunks_token_count_check" CHECK (((token_count IS NULL) OR (token_count >= 0)));
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_created_by_fkey" FOREIGN KEY (created_by) REFERENCES auth.users(id) ON DELETE SET NULL;
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_org_agent_fk" FOREIGN KEY (organization_id, agent_id) REFERENCES agents(organization_id, id) ON DELETE SET NULL (agent_id);
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_org_id_unique" UNIQUE (organization_id, id);
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_source_type_check" CHECK ((source_type = ANY (ARRAY['text'::text, 'file'::text, 'url'::text, 'integration'::text])));
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_status_check" CHECK ((status = ANY (ARRAY['pending'::text, 'processing'::text, 'ready'::text, 'failed'::text, 'archived'::text])));
ALTER TABLE "public"."knowledge_documents" ADD CONSTRAINT "knowledge_documents_title_check" CHECK (((length(btrim(title)) >= 1) AND (length(btrim(title)) <= 300)));
ALTER TABLE "public"."messages" ADD CONSTRAINT "messages_conversation_owner_fk" FOREIGN KEY (conversation_id, user_id) REFERENCES conversations(id, user_id) ON DELETE CASCADE;
ALTER TABLE "public"."messages" ADD CONSTRAINT "messages_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."messages" ADD CONSTRAINT "messages_role_check" CHECK ((role = ANY (ARRAY['user'::text, 'assistant'::text, 'system'::text])));
ALTER TABLE "public"."messages" ADD CONSTRAINT "messages_user_id_fkey" FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;
ALTER TABLE "public"."organization_members" ADD CONSTRAINT "organization_members_department_fk" FOREIGN KEY (organization_id, department_id) REFERENCES departments(organization_id, id) ON DELETE SET NULL (department_id);
ALTER TABLE "public"."organization_members" ADD CONSTRAINT "organization_members_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."organization_members" ADD CONSTRAINT "organization_members_organization_id_user_id_key" UNIQUE (organization_id, user_id);
ALTER TABLE "public"."organization_members" ADD CONSTRAINT "organization_members_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."organization_members" ADD CONSTRAINT "organization_members_role_check" CHECK ((role = ANY (ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text, 'viewer'::text])));
ALTER TABLE "public"."organization_members" ADD CONSTRAINT "organization_members_status_check" CHECK ((status = ANY (ARRAY['active'::text, 'suspended'::text])));
ALTER TABLE "public"."organization_members" ADD CONSTRAINT "organization_members_user_id_fkey" FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;
ALTER TABLE "public"."organizations" ADD CONSTRAINT "organizations_created_by_fkey" FOREIGN KEY (created_by) REFERENCES auth.users(id) ON DELETE RESTRICT;
ALTER TABLE "public"."organizations" ADD CONSTRAINT "organizations_default_locale_check" CHECK ((default_locale = ANY (ARRAY['fa'::text, 'en'::text, 'ar'::text])));
ALTER TABLE "public"."organizations" ADD CONSTRAINT "organizations_name_check" CHECK (((length(btrim(name)) >= 2) AND (length(btrim(name)) <= 120)));
ALTER TABLE "public"."organizations" ADD CONSTRAINT "organizations_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."organizations" ADD CONSTRAINT "organizations_slug_check" CHECK ((slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'::text));
ALTER TABLE "public"."organizations" ADD CONSTRAINT "organizations_slug_key" UNIQUE (slug);
ALTER TABLE "public"."organizations" ADD CONSTRAINT "organizations_status_check" CHECK ((status = ANY (ARRAY['active'::text, 'suspended'::text])));
ALTER TABLE "public"."profiles" ADD CONSTRAINT "profiles_id_fkey" FOREIGN KEY (id) REFERENCES auth.users(id) ON DELETE CASCADE;
ALTER TABLE "public"."profiles" ADD CONSTRAINT "profiles_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."tool_registry" ADD CONSTRAINT "tool_registry_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."tool_registry" ADD CONSTRAINT "tool_registry_organization_id_tool_key_key" UNIQUE (organization_id, tool_key);
ALTER TABLE "public"."tool_registry" ADD CONSTRAINT "tool_registry_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."tool_registry" ADD CONSTRAINT "tool_registry_risk_level_check" CHECK ((risk_level = ANY (ARRAY['low'::text, 'medium'::text, 'high'::text, 'critical'::text])));
ALTER TABLE "public"."tool_registry" ADD CONSTRAINT "tool_registry_tool_key_check" CHECK ((tool_key ~ '^[a-z0-9][a-z0-9._-]{1,100}$'::text));
ALTER TABLE "public"."user_settings" ADD CONSTRAINT "user_settings_pkey" PRIMARY KEY (user_id);
ALTER TABLE "public"."user_settings" ADD CONSTRAINT "user_settings_user_id_fkey" FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;
ALTER TABLE "public"."workflow_registry" ADD CONSTRAINT "workflow_registry_organization_id_fkey" FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE CASCADE;
ALTER TABLE "public"."workflow_registry" ADD CONSTRAINT "workflow_registry_organization_id_workflow_key_key" UNIQUE (organization_id, workflow_key);
ALTER TABLE "public"."workflow_registry" ADD CONSTRAINT "workflow_registry_pkey" PRIMARY KEY (id);
ALTER TABLE "public"."workflow_registry" ADD CONSTRAINT "workflow_registry_risk_level_check" CHECK ((risk_level = ANY (ARRAY['low'::text, 'medium'::text, 'high'::text, 'critical'::text])));
ALTER TABLE "public"."workflow_registry" ADD CONSTRAINT "workflow_registry_workflow_key_check" CHECK ((workflow_key ~ '^[a-z0-9][a-z0-9._-]{1,100}$'::text));

-- Standalone indexes (constraint-backed primary/unique indexes are created by constraints).
CREATE INDEX agent_runs_org_agent_idx ON public.agent_runs USING btree (organization_id, agent_id);
CREATE INDEX agent_runs_org_created_idx ON public.agent_runs USING btree (organization_id, created_at DESC);
CREATE INDEX agent_runs_user_created_idx ON public.agent_runs USING btree (user_id, created_at DESC);
CREATE INDEX agents_created_by_idx ON public.agents USING btree (created_by);
CREATE INDEX agents_org_enabled_idx ON public.agents USING btree (organization_id, is_enabled);
CREATE INDEX audit_events_actor_user_idx ON public.audit_events USING btree (actor_user_id);
CREATE INDEX audit_events_org_created_idx ON public.audit_events USING btree (organization_id, created_at DESC);
CREATE INDEX conversations_org_agent_idx ON public.conversations USING btree (organization_id, agent_id);
CREATE INDEX conversations_org_user_idx ON public.conversations USING btree (organization_id, user_id, created_at DESC);
CREATE INDEX conversations_user_created_idx ON public.conversations USING btree (user_id, created_at DESC);
CREATE INDEX knowledge_chunks_embedding_hnsw ON public.knowledge_chunks USING hnsw (embedding vector_cosine_ops) WHERE (embedding IS NOT NULL);
CREATE INDEX knowledge_chunks_org_doc_idx ON public.knowledge_chunks USING btree (organization_id, document_id);
CREATE INDEX knowledge_documents_created_by_idx ON public.knowledge_documents USING btree (created_by);
CREATE INDEX knowledge_documents_org_agent_idx ON public.knowledge_documents USING btree (organization_id, agent_id);
CREATE INDEX knowledge_documents_org_status_idx ON public.knowledge_documents USING btree (organization_id, status);
CREATE INDEX messages_conversation_created_idx ON public.messages USING btree (conversation_id, created_at);
CREATE INDEX messages_conversation_user_idx ON public.messages USING btree (conversation_id, user_id);
CREATE INDEX messages_user_created_idx ON public.messages USING btree (user_id, created_at DESC);
CREATE INDEX organization_members_org_department_idx ON public.organization_members USING btree (organization_id, department_id);
CREATE INDEX organization_members_org_role_idx ON public.organization_members USING btree (organization_id, role, status);
CREATE INDEX organization_members_user_idx ON public.organization_members USING btree (user_id, status);
CREATE INDEX organizations_created_by_idx ON public.organizations USING btree (created_by);

CREATE OR REPLACE FUNCTION private.handle_new_user()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
begin
  insert into public.profiles (id)
  values (new.id)
  on conflict (id) do nothing;

  return new;
end;
$function$;
ALTER FUNCTION private.handle_new_user() OWNER TO "postgres";
CREATE OR REPLACE FUNCTION private.has_org_role(p_org_id uuid, p_roles text[])
 RETURNS boolean
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
  select exists (
    select 1 from public.organization_members m
    where m.organization_id = p_org_id
      and m.user_id = (select auth.uid())
      and m.status = 'active'
      and m.role = any(p_roles)
  );
$function$;
ALTER FUNCTION private.has_org_role(uuid,text[]) OWNER TO "postgres";
GRANT EXECUTE ON FUNCTION private.has_org_role(uuid,text[]) TO "authenticated";
CREATE OR REPLACE FUNCTION private.is_org_member(p_org_id uuid)
 RETURNS boolean
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
  select exists (
    select 1 from public.organization_members m
    where m.organization_id = p_org_id
      and m.user_id = (select auth.uid())
      and m.status = 'active'
  );
$function$;
ALTER FUNCTION private.is_org_member(uuid) OWNER TO "postgres";
GRANT EXECUTE ON FUNCTION private.is_org_member(uuid) TO "authenticated";
CREATE OR REPLACE FUNCTION private.prevent_membership_identity_change()
 RETURNS trigger
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'public'
AS $function$
begin
  if new.organization_id <> old.organization_id or new.user_id <> old.user_id then
    raise exception 'Membership organization and user are immutable';
  end if;
  return new;
end;
$function$;
ALTER FUNCTION private.prevent_membership_identity_change() OWNER TO "postgres";
CREATE OR REPLACE FUNCTION public.create_organization(p_name text, p_slug text)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public'
AS $function$
declare v_org_id uuid;
begin
  if auth.uid() is null then
    raise exception 'Authentication required' using errcode = '28000';
  end if;
  insert into public.organizations(name,slug,created_by)
  values (btrim(p_name), lower(btrim(p_slug)), auth.uid())
  returning id into v_org_id;
  insert into public.organization_members(organization_id,user_id,role,status)
  values (v_org_id,auth.uid(),'owner','active');
  return v_org_id;
end;
$function$;
CREATE OR REPLACE FUNCTION public.search_knowledge_chunks(p_organization_id uuid, p_query_embedding vector, p_match_count integer DEFAULT 8, p_agent_id uuid DEFAULT NULL::uuid)
 RETURNS TABLE(chunk_id uuid, document_id uuid, content text, metadata jsonb, similarity real)
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'public', 'extensions', 'private'
AS $function$
  select kc.id, kc.document_id, kc.content, kc.metadata,
         (1 - (kc.embedding <=> p_query_embedding))::real as similarity
  from public.knowledge_chunks kc
  join public.knowledge_documents kd
    on kd.id = kc.document_id and kd.organization_id = kc.organization_id
  where kc.organization_id = p_organization_id
    and kd.status = 'ready'
    and (p_agent_id is null or kd.agent_id is null or kd.agent_id = p_agent_id)
    and kc.embedding is not null
    and private.is_org_member(p_organization_id)
  order by kc.embedding <=> p_query_embedding
  limit greatest(1, least(coalesce(p_match_count,8),50));
$function$;
CREATE OR REPLACE FUNCTION public.set_org_updated_at()
 RETURNS trigger
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'public'
AS $function$
begin
  new.updated_at = now();
  return new;
end;
$function$;
CREATE OR REPLACE FUNCTION public.set_updated_at()
 RETURNS trigger
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog'
AS $function$
begin
  new.updated_at = pg_catalog.now();
  return new;
end;
$function$;

-- trigger:public.agents.agents_set_updated_at
CREATE TRIGGER agents_set_updated_at BEFORE UPDATE ON agents FOR EACH ROW EXECUTE FUNCTION set_org_updated_at();
-- trigger:public.conversations.conversations_set_updated_at
CREATE TRIGGER conversations_set_updated_at BEFORE UPDATE ON conversations FOR EACH ROW EXECUTE FUNCTION set_updated_at();
-- trigger:public.departments.departments_set_updated_at
CREATE TRIGGER departments_set_updated_at BEFORE UPDATE ON departments FOR EACH ROW EXECUTE FUNCTION set_org_updated_at();
-- trigger:public.knowledge_documents.knowledge_documents_set_updated_at
CREATE TRIGGER knowledge_documents_set_updated_at BEFORE UPDATE ON knowledge_documents FOR EACH ROW EXECUTE FUNCTION set_org_updated_at();
-- trigger:public.organization_members.organization_members_identity_immutable
CREATE TRIGGER organization_members_identity_immutable BEFORE UPDATE ON organization_members FOR EACH ROW EXECUTE FUNCTION private.prevent_membership_identity_change();
-- trigger:public.organizations.organizations_set_updated_at
CREATE TRIGGER organizations_set_updated_at BEFORE UPDATE ON organizations FOR EACH ROW EXECUTE FUNCTION set_org_updated_at();
-- trigger:public.profiles.profiles_set_updated_at
CREATE TRIGGER profiles_set_updated_at BEFORE UPDATE ON profiles FOR EACH ROW EXECUTE FUNCTION set_updated_at();
-- trigger:public.tool_registry.tool_registry_set_updated_at
CREATE TRIGGER tool_registry_set_updated_at BEFORE UPDATE ON tool_registry FOR EACH ROW EXECUTE FUNCTION set_org_updated_at();
-- trigger:public.user_settings.user_settings_set_updated_at
CREATE TRIGGER user_settings_set_updated_at BEFORE UPDATE ON user_settings FOR EACH ROW EXECUTE FUNCTION set_updated_at();
-- trigger:public.workflow_registry.workflow_registry_set_updated_at
CREATE TRIGGER workflow_registry_set_updated_at BEFORE UPDATE ON workflow_registry FOR EACH ROW EXECUTE FUNCTION set_org_updated_at();
-- trigger:auth.users.on_auth_user_created
CREATE TRIGGER on_auth_user_created AFTER INSERT ON auth.users FOR EACH ROW EXECUTE FUNCTION private.handle_new_user();

ALTER TABLE "public"."agent_runs" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."agents" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."audit_events" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."conversations" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."departments" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."knowledge_chunks" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."knowledge_documents" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."messages" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."organization_members" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."organizations" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."profiles" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."tool_registry" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."user_settings" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."workflow_registry" ENABLE ROW LEVEL SECURITY;

CREATE POLICY "agent_runs_select" ON "public"."agent_runs" AS PERMISSIVE FOR SELECT TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) OR private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text])));
CREATE POLICY "agents_delete_manage" ON "public"."agents" AS PERMISSIVE FOR DELETE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text]));
CREATE POLICY "agents_insert_manage" ON "public"."agents" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text]));
CREATE POLICY "agents_select_member" ON "public"."agents" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.is_org_member(organization_id));
CREATE POLICY "agents_update_manage" ON "public"."agents" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text])) WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text]));
CREATE POLICY "audit_events_select_admin" ON "public"."audit_events" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text]));
CREATE POLICY "conversations_delete_scoped" ON "public"."conversations" AS PERMISSIVE FOR DELETE TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) AND ((organization_id IS NULL) OR private.is_org_member(organization_id))));
CREATE POLICY "conversations_insert_scoped" ON "public"."conversations" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (((user_id = ( SELECT auth.uid() AS uid)) AND ((organization_id IS NULL) OR private.is_org_member(organization_id))));
CREATE POLICY "conversations_select_scoped" ON "public"."conversations" AS PERMISSIVE FOR SELECT TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) AND ((organization_id IS NULL) OR private.is_org_member(organization_id))));
CREATE POLICY "conversations_update_scoped" ON "public"."conversations" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) AND ((organization_id IS NULL) OR private.is_org_member(organization_id)))) WITH CHECK (((user_id = ( SELECT auth.uid() AS uid)) AND ((organization_id IS NULL) OR private.is_org_member(organization_id))));
CREATE POLICY "departments_delete_manage" ON "public"."departments" AS PERMISSIVE FOR DELETE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text]));
CREATE POLICY "departments_insert_manage" ON "public"."departments" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text]));
CREATE POLICY "departments_select_member" ON "public"."departments" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.is_org_member(organization_id));
CREATE POLICY "departments_update_manage" ON "public"."departments" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text])) WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text]));
CREATE POLICY "knowledge_chunks_delete_manage" ON "public"."knowledge_chunks" AS PERMISSIVE FOR DELETE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text]));
CREATE POLICY "knowledge_chunks_insert_manage" ON "public"."knowledge_chunks" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text]));
CREATE POLICY "knowledge_chunks_select_member" ON "public"."knowledge_chunks" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.is_org_member(organization_id));
CREATE POLICY "knowledge_chunks_update_manage" ON "public"."knowledge_chunks" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text])) WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text]));
CREATE POLICY "knowledge_documents_delete_manage" ON "public"."knowledge_documents" AS PERMISSIVE FOR DELETE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text]));
CREATE POLICY "knowledge_documents_insert_manage" ON "public"."knowledge_documents" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text]));
CREATE POLICY "knowledge_documents_select_member" ON "public"."knowledge_documents" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.is_org_member(organization_id));
CREATE POLICY "knowledge_documents_update_manage" ON "public"."knowledge_documents" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text])) WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text]));
CREATE POLICY "messages_delete_scoped" ON "public"."messages" AS PERMISSIVE FOR DELETE TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) AND (EXISTS ( SELECT 1
   FROM conversations c
  WHERE ((c.id = messages.conversation_id) AND (c.user_id = ( SELECT auth.uid() AS uid)) AND ((c.organization_id IS NULL) OR private.is_org_member(c.organization_id)))))));
CREATE POLICY "messages_insert_scoped" ON "public"."messages" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (((user_id = ( SELECT auth.uid() AS uid)) AND (EXISTS ( SELECT 1
   FROM conversations c
  WHERE ((c.id = messages.conversation_id) AND (c.user_id = ( SELECT auth.uid() AS uid)) AND ((c.organization_id IS NULL) OR private.is_org_member(c.organization_id)))))));
CREATE POLICY "messages_select_scoped" ON "public"."messages" AS PERMISSIVE FOR SELECT TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) AND (EXISTS ( SELECT 1
   FROM conversations c
  WHERE ((c.id = messages.conversation_id) AND (c.user_id = ( SELECT auth.uid() AS uid)) AND ((c.organization_id IS NULL) OR private.is_org_member(c.organization_id)))))));
CREATE POLICY "messages_update_scoped" ON "public"."messages" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) AND (EXISTS ( SELECT 1
   FROM conversations c
  WHERE ((c.id = messages.conversation_id) AND (c.user_id = ( SELECT auth.uid() AS uid)) AND ((c.organization_id IS NULL) OR private.is_org_member(c.organization_id))))))) WITH CHECK (((user_id = ( SELECT auth.uid() AS uid)) AND (EXISTS ( SELECT 1
   FROM conversations c
  WHERE ((c.id = messages.conversation_id) AND (c.user_id = ( SELECT auth.uid() AS uid)) AND ((c.organization_id IS NULL) OR private.is_org_member(c.organization_id)))))));
CREATE POLICY "organization_members_delete_admin" ON "public"."organization_members" AS PERMISSIVE FOR DELETE TO "authenticated" USING (((role <> 'owner'::text) AND private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text])));
CREATE POLICY "organization_members_insert_admin" ON "public"."organization_members" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (((role <> 'owner'::text) AND private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text])));
CREATE POLICY "organization_members_select" ON "public"."organization_members" AS PERMISSIVE FOR SELECT TO "authenticated" USING (((user_id = ( SELECT auth.uid() AS uid)) OR private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text, 'manager'::text])));
CREATE POLICY "organization_members_update_admin" ON "public"."organization_members" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (((role <> 'owner'::text) AND private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text]))) WITH CHECK (((role <> 'owner'::text) AND private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text])));
CREATE POLICY "organizations_select_member" ON "public"."organizations" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.is_org_member(id));
CREATE POLICY "organizations_update_admin" ON "public"."organizations" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (private.has_org_role(id, ARRAY['owner'::text, 'admin'::text])) WITH CHECK (private.has_org_role(id, ARRAY['owner'::text, 'admin'::text]));
CREATE POLICY "profiles_delete_own" ON "public"."profiles" AS PERMISSIVE FOR DELETE TO "authenticated" USING ((( SELECT auth.uid() AS uid) = id));
CREATE POLICY "profiles_insert_own" ON "public"."profiles" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK ((( SELECT auth.uid() AS uid) = id));
CREATE POLICY "profiles_select_own" ON "public"."profiles" AS PERMISSIVE FOR SELECT TO "authenticated" USING ((( SELECT auth.uid() AS uid) = id));
CREATE POLICY "profiles_update_own" ON "public"."profiles" AS PERMISSIVE FOR UPDATE TO "authenticated" USING ((( SELECT auth.uid() AS uid) = id)) WITH CHECK ((( SELECT auth.uid() AS uid) = id));
CREATE POLICY "tool_registry_delete_manage" ON "public"."tool_registry" AS PERMISSIVE FOR DELETE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text]));
CREATE POLICY "tool_registry_insert_manage" ON "public"."tool_registry" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text]));
CREATE POLICY "tool_registry_select_member" ON "public"."tool_registry" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.is_org_member(organization_id));
CREATE POLICY "tool_registry_update_manage" ON "public"."tool_registry" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text])) WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text]));
CREATE POLICY "user_settings_delete_own" ON "public"."user_settings" AS PERMISSIVE FOR DELETE TO "authenticated" USING ((( SELECT auth.uid() AS uid) = user_id));
CREATE POLICY "user_settings_insert_own" ON "public"."user_settings" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK ((( SELECT auth.uid() AS uid) = user_id));
CREATE POLICY "user_settings_select_own" ON "public"."user_settings" AS PERMISSIVE FOR SELECT TO "authenticated" USING ((( SELECT auth.uid() AS uid) = user_id));
CREATE POLICY "user_settings_update_own" ON "public"."user_settings" AS PERMISSIVE FOR UPDATE TO "authenticated" USING ((( SELECT auth.uid() AS uid) = user_id)) WITH CHECK ((( SELECT auth.uid() AS uid) = user_id));
CREATE POLICY "workflow_registry_delete_manage" ON "public"."workflow_registry" AS PERMISSIVE FOR DELETE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text]));
CREATE POLICY "workflow_registry_insert_manage" ON "public"."workflow_registry" AS PERMISSIVE FOR INSERT TO "authenticated" WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text]));
CREATE POLICY "workflow_registry_select_member" ON "public"."workflow_registry" AS PERMISSIVE FOR SELECT TO "authenticated" USING (private.is_org_member(organization_id));
CREATE POLICY "workflow_registry_update_manage" ON "public"."workflow_registry" AS PERMISSIVE FOR UPDATE TO "authenticated" USING (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text])) WITH CHECK (private.has_org_role(organization_id, ARRAY['owner'::text, 'admin'::text]));

GRANT USAGE ON SCHEMA "private" TO "authenticated";
GRANT CREATE ON SCHEMA "private" TO "postgres";
GRANT USAGE ON SCHEMA "private" TO "postgres";
GRANT USAGE ON SCHEMA "public" TO PUBLIC;
GRANT USAGE ON SCHEMA "public" TO "anon";
GRANT USAGE ON SCHEMA "public" TO "authenticated";
GRANT CREATE ON SCHEMA "public" TO "pg_database_owner";
GRANT USAGE ON SCHEMA "public" TO "pg_database_owner";
GRANT USAGE ON SCHEMA "public" TO "postgres";
GRANT USAGE ON SCHEMA "public" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."agent_runs" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."agent_runs" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."agent_runs" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."agents" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."agents" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."agents" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."audit_events" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."audit_events" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."audit_events" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."conversations" TO "anon";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."conversations" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."conversations" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."conversations" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."departments" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."departments" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."departments" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."knowledge_chunks" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."knowledge_chunks" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."knowledge_chunks" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."knowledge_documents" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."knowledge_documents" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."knowledge_documents" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."messages" TO "anon";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."messages" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."messages" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."messages" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."organization_members" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."organization_members" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."organization_members" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."organizations" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."organizations" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."organizations" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."profiles" TO "anon";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."profiles" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."profiles" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."profiles" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."tool_registry" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."tool_registry" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."tool_registry" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."user_settings" TO "anon";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."user_settings" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."user_settings" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."user_settings" TO "service_role";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."workflow_registry" TO "authenticated";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."workflow_registry" TO "postgres";
GRANT DELETE, INSERT, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE ON TABLE "public"."workflow_registry" TO "service_role";

-- REVIEW REQUIRED: observed ALTER DEFAULT PRIVILEGES are recorded in the JSON snapshot.
-- They are not replayed here because current defaults include broad privileges for anon/authenticated/service_role.
-- Review function/table/sequence default ACLs and restore only the least-privilege policy approved for the target environment.
-- REVIEW REQUIRED: validate extension versions, role availability, Supabase auth schema dependencies, and function ownership.
