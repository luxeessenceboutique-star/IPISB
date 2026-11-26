-- ============================================================
-- L91 — Demandes d'achat : référentiel des services gérable
-- ============================================================
-- Le champ « Service » des demandes d'achat utilisait une liste figée dans
-- le code. Cette table permet à l'administrateur d'ajouter de nouveaux
-- services depuis le formulaire de demande d'achat.
--
-- À exécuter dans : Supabase → SQL Editor
-- ============================================================

BEGIN;

CREATE TABLE IF NOT EXISTS purchase_services (
  id         uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
  label      text        NOT NULL UNIQUE,
  sort_order integer     NOT NULL DEFAULT 0,
  created_by uuid        REFERENCES auth.users(id) ON DELETE SET NULL,
  created_at timestamptz DEFAULT now()
);

ALTER TABLE purchase_services ENABLE ROW LEVEL SECURITY;
-- Pas de policy → accès backend (service key) seul.

INSERT INTO purchase_services (label, sort_order) VALUES
  ('Direction', 1), ('Scolarité', 2), ('Comptabilité', 3), ('Ressources humaines', 4),
  ('Informatique', 5), ('Économat / Logistique', 6), ('Pédagogie', 7),
  ('Communication', 8), ('Maintenance', 9)
ON CONFLICT (label) DO NOTHING;

COMMIT;
