-- ============================================================
-- L95 — Espace employé (libre-service RH)
-- ============================================================
-- 1) Lien compte utilisateur ↔ fiche employé : chacun retrouve SA fiche
--    (congés, documents, formations). Défini par l'admin / QHSE dans
--    RH → Demandes → « Comptes liés » ; à défaut, rapprochement par e-mail.
-- 2) employee_requests : demandes de documents (attestation de travail,
--    bulletin de paie…) et autres besoins (matériel, formation, mise à jour…)
--    soumises par les employés et traitées par l'admin / QHSE.
--
-- À exécuter dans : Supabase → SQL Editor
-- ============================================================

BEGIN;

ALTER TABLE public.employees
  ADD COLUMN IF NOT EXISTS user_id uuid REFERENCES auth.users(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX IF NOT EXISTS employees_user_id_key ON public.employees(user_id) WHERE user_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.employee_requests (
  id          uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
  user_id     uuid        NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  employee_id uuid        REFERENCES public.employees(id) ON DELETE SET NULL,
  kind        text        NOT NULL CHECK (kind IN ('document', 'besoin')),
  category    text        NOT NULL,             -- ex. attestation_travail | materiel | formation…
  details     text,
  status      text        NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'in_progress', 'done', 'rejected', 'cancelled')),
  hr_note     text,                             -- réponse de l'admin / QHSE
  file_path   text,                             -- document fourni (bucket employee-files)
  file_name   text,
  handled_by  uuid        REFERENCES auth.users(id) ON DELETE SET NULL,
  handled_at  timestamptz,
  created_at  timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_employee_requests_user   ON public.employee_requests(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_employee_requests_status ON public.employee_requests(status);

ALTER TABLE public.employee_requests ENABLE ROW LEVEL SECURITY;
-- Pas de policy → accès backend (service key) seul.

COMMIT;
