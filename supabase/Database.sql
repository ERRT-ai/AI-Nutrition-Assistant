-- WARNING: This schema is for context only and is not meant to be run.
-- Table order and constraints may not be valid for execution.

CREATE TABLE public.daily_summaries (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  summary_date date NOT NULL,
  meals_count integer NOT NULL DEFAULT 0 CHECK (meals_count >= 0),
  total_calories numeric,
  total_sodium_mg numeric,
  total_sugar_g numeric,
  overall_risk text CHECK (overall_risk IS NULL OR (overall_risk = ANY (ARRAY['low'::text, 'medium'::text, 'high'::text]))),
  generated_summary text,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT daily_summaries_pkey PRIMARY KEY (id),
  CONSTRAINT daily_summaries_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id)
);
CREATE TABLE public.exercise_logs (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  log_date date NOT NULL,
  activity_name text NOT NULL,
  intensity text,
  met_value numeric NOT NULL,
  duration_min integer NOT NULL,
  calories_burned integer NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT exercise_logs_pkey PRIMARY KEY (id),
  CONSTRAINT exercise_logs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id)
);
CREATE TABLE public.report_items (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  report_id uuid NOT NULL,
  food_name text NOT NULL,
  estimated_portion numeric,
  portion_unit text,
  calories numeric,
  protein_g numeric,
  fat_g numeric,
  carbs_g numeric,
  sodium_mg numeric,
  sugar_g numeric,
  fiber_g numeric,
  confidence_score numeric CHECK (confidence_score IS NULL OR confidence_score >= 0::numeric AND confidence_score <= 100::numeric),
  notes text,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT report_items_pkey PRIMARY KEY (id),
  CONSTRAINT report_items_report_id_fkey FOREIGN KEY (report_id) REFERENCES public.reports(id)
);
CREATE TABLE public.report_summaries (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  report_id uuid NOT NULL UNIQUE,
  summary_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  analysis_method text,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT report_summaries_pkey PRIMARY KEY (id),
  CONSTRAINT report_summaries_report_id_fkey FOREIGN KEY (report_id) REFERENCES public.reports(id)
);
CREATE TABLE public.reports (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  title text NOT NULL,
  report_date date NOT NULL DEFAULT CURRENT_DATE,
  source_type text NOT NULL DEFAULT 'mixed'::text CHECK (source_type = ANY (ARRAY['chat'::text, 'image'::text, 'mixed'::text])),
  image_url text,
  status text NOT NULL DEFAULT 'final'::text CHECK (status = ANY (ARRAY['draft'::text, 'final'::text])),
  risk_level text CHECK (risk_level IS NULL OR (risk_level = ANY (ARRAY['low'::text, 'medium'::text, 'high'::text]))),
  final_summary text,
  recommendation text,
  total_calories numeric,
  total_protein_g numeric,
  total_fat_g numeric,
  total_carbs_g numeric,
  total_sodium_mg numeric,
  total_sugar_g numeric,
  total_fiber_g numeric,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT reports_pkey PRIMARY KEY (id),
  CONSTRAINT reports_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id)
);
CREATE TABLE public.user_custom_activities (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  activity_name text NOT NULL,
  intensity text,
  met_value numeric NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT user_custom_activities_pkey PRIMARY KEY (id),
  CONSTRAINT user_custom_activities_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id)
);
CREATE TABLE public.user_custom_ingredients (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  name text NOT NULL,
  serving_weight_g numeric NOT NULL DEFAULT 100,
  calories_kcal numeric NOT NULL DEFAULT 0,
  protein_g numeric NOT NULL DEFAULT 0,
  carbs_g numeric NOT NULL DEFAULT 0,
  fat_g numeric NOT NULL DEFAULT 0,
  sugar_g numeric NOT NULL DEFAULT 0,
  sodium_mg numeric NOT NULL DEFAULT 0,
  fiber_g numeric NOT NULL DEFAULT 0,
  calories_per_100g numeric,
  protein_per_100g numeric,
  carbs_per_100g numeric,
  fat_per_100g numeric,
  sugar_per_100g numeric,
  sodium_per_100g numeric,
  fiber_per_100g numeric,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT user_custom_ingredients_pkey PRIMARY KEY (id),
  CONSTRAINT user_custom_ingredients_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id)
);
CREATE TABLE public.user_profiles (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL UNIQUE,
  name text,
  age integer CHECK (age IS NULL OR age >= 0),
  gender text,
  height_cm numeric CHECK (height_cm IS NULL OR height_cm > 0::numeric),
  weight_kg numeric CHECK (weight_kg IS NULL OR weight_kg > 0::numeric),
  goal text,
  restrictions text,
  health_notes text,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  avatar_url text,
  activity_level text DEFAULT 'lightly_active'::text,
  CONSTRAINT user_profiles_pkey PRIMARY KEY (id),
  CONSTRAINT user_profiles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id)
);
CREATE TABLE public.users (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  supabase_auth_id uuid UNIQUE,
  email text NOT NULL UNIQUE,
  display_name text,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT users_pkey PRIMARY KEY (id)
);