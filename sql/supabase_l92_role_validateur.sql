-- ============================================================
-- L92 — Rôle « validateur » (Comptabilité)
-- ============================================================
-- Un validateur tranche tout ce que soumettent V0 (formateurs, assistantes
-- RH, comptable) et V1 (comptabilité) en Comptabilité — demandes d'achat,
-- commandes, réceptions, avances de caisse / de mission, saisies caissier,
-- règlements — comme l'admin, mais SANS les pouvoirs d'administration
-- (gestion des utilisateurs, paramétrage, annulation, suppression).
-- Les droits eux-mêmes sont appliqués côté API (deps.py).
--
-- À exécuter dans : Supabase → SQL Editor
-- NB : ALTER TYPE ... ADD VALUE ne peut pas tourner dans une transaction —
-- exécuter tel quel, sans BEGIN/COMMIT.
-- ============================================================

ALTER TYPE app_role ADD VALUE IF NOT EXISTS 'validateur';
