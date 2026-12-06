-- ============================================================
-- L94 — Échéancier de DA / règlements d'achat : mode « Caisse sociale »
-- ============================================================
-- Le mode de règlement d'une échéance (et du versement qui la solde) peut
-- désormais être « Caisse sociale » — clé « caisse_secondaire », la même que
-- pour les avances de caisse / de mission (L46, L51). « caisse_sociale » reste
-- la clé historique de la « Caisse comptable ».
-- Plafond de 4 500 MAD par règlement en caisse, appliqué côté API.
--
-- À exécuter dans : Supabase → SQL Editor
-- ============================================================

BEGIN;

ALTER TABLE public.purchase_installments
  DROP CONSTRAINT IF EXISTS purchase_installments_payment_mode_check;
ALTER TABLE public.purchase_installments
  ADD CONSTRAINT purchase_installments_payment_mode_check
  CHECK (payment_mode IN ('ov_permanent', 'ov_ponctuel', 'cheque', 'caisse_sociale', 'caisse_secondaire', 'autre'));

ALTER TABLE public.purchase_payments
  DROP CONSTRAINT IF EXISTS purchase_payments_payment_method_check;
ALTER TABLE public.purchase_payments
  ADD CONSTRAINT purchase_payments_payment_method_check
  CHECK (payment_method IN ('ov_permanent', 'ov_ponctuel', 'cheque', 'caisse_sociale', 'caisse_secondaire', 'autre'));

COMMIT;
