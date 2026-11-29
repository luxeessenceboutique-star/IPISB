-- ============================================================
-- L93 — Demandes d'achat : référentiel Imputation / Code analytique
-- ============================================================
-- Les champs « Imputation » et « Code analytique » étaient saisis à la main.
-- Ils deviennent une liste : choisir l'imputation remplit le code analytique.
-- L'administrateur peut ajouter de nouvelles imputations depuis le formulaire.
--
-- À exécuter dans : Supabase → SQL Editor
-- ============================================================

BEGIN;

CREATE TABLE IF NOT EXISTS purchase_imputations (
  id         uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
  label      text        NOT NULL UNIQUE,
  code       text        NOT NULL UNIQUE,
  sort_order integer     NOT NULL DEFAULT 0,
  created_by uuid        REFERENCES auth.users(id) ON DELETE SET NULL,
  created_at timestamptz DEFAULT now()
);

ALTER TABLE purchase_imputations ENABLE ROW LEVEL SECURITY;
-- Pas de policy → accès backend (service key) seul.

INSERT INTO purchase_imputations (label, code, sort_order) VALUES
  ('Digitalisation',        'D0002', 1),
  ('Projet Dakhla',         'P0006', 2),
  ('Projet Dar Bouazza',    'P0002', 3),
  ('Projet El Jadida',      'P0001', 4),
  ('Projet Errahma',        'P0003', 5),
  ('Projet Had Soualem',    'P0004', 6),
  ('Projet Sidi Bennour',   'P0005', 7),
  ('Ecole des infirmiers',  'E0001', 8),
  ('QHSE',                  'Q0001', 9),
  ('Système Qualité',       'Q0002', 10),
  ('Communication',         'C0001', 11),
  ('Direction IPISB',       'D0001', 12)
ON CONFLICT (label) DO NOTHING;

COMMIT;
