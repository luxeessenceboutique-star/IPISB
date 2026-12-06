import { createFileRoute, redirect } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { supabase } from "@/integrations/supabase/client";
import { LayoutGrid, Truck, Building2, Tags, TrendingUp, FileText, PiggyBank, ClipboardList, History, CreditCard, Package, Wallet, ShieldCheck, Inbox, NotebookPen, Plane, Landmark, ScrollText, DoorClosed, Eye, HandCoins } from "lucide-react";
import { PageHead, SegTabs } from "@/components/dashboard/ui";
import { useAuth } from "@/lib/auth";
import { AccountingValidations, MySubmissions } from "@/components/accounting/Approvals";
import { AccountingOverview } from "@/components/accounting/Overview";
import { AccountingPurchases } from "@/components/accounting/Purchases";
import { AccountingPurchaseRequests } from "@/components/accounting/PurchaseRequests";
import { AccountingSuppliers } from "@/components/accounting/Suppliers";
import { AccountingCategories } from "@/components/accounting/Categories";
import { AccountingRevenues } from "@/components/accounting/Revenues";
import { AccountingInvoices } from "@/components/accounting/Invoices";
import { AccountingBudgets } from "@/components/accounting/Budgets";
import { AccountingJournal } from "@/components/accounting/Journal";
import { AccountingCashJournal } from "@/components/accounting/CashJournal";
import { AccountingBankJournal } from "@/components/accounting/BankJournal";
import { AccountingCheques } from "@/components/accounting/Cheques";
import { AccountingCashNotes } from "@/components/accounting/CashNotes";
import { AccountingMissionNotes } from "@/components/accounting/MissionNotes";
import { AccountingPayments } from "@/components/accounting/Payments";
import { AccountingInventory } from "@/components/accounting/Inventory";
import { AccountingLocaux } from "@/components/accounting/Locaux";
import { AccountingTuitionTracking } from "@/components/accounting/TuitionTracking";
import { useUrlTab } from "@/lib/useUrlTab";
import { AccountingCollections } from "@/components/accounting/Collections";
import { TuitionCollect } from "@/components/accounting/TuitionCollect";

export const Route = createFileRoute("/dashboard/accounting")({
  validateSearch: (s: Record<string, unknown>) => ({
    tab: typeof s.tab === "string" ? s.tab : undefined,
    scope: s.scope === "formation_initiale" || s.scope === "formation_continue" ? (s.scope as "formation_initiale" | "formation_continue") : undefined,
  }),
  beforeLoad: async () => {
    const { data: sess } = await supabase.auth.getSession();
    if (!sess.session) throw redirect({ to: "/auth" });
    // Admin/comptabilité (plein accès), comptable (lecture seule) et caissier (saisie → validation).
    const { data } = await supabase
      .from("user_roles")
      .select("role")
      .eq("user_id", sess.session.user.id)
      .in("role", ["admin", "comptabilite", "accountant", "cashier", "validateur"]);
    if (!data?.length) throw redirect({ to: "/dashboard" });
  },
  component: AccountingPage,
});

const sans = '"Plus Jakarta Sans", system-ui, sans-serif';

type Tab = "overview" | "tuition" | "collections" | "revenues" | "invoices" | "purchase_requests" | "purchases" | "payments" | "inventory" | "locaux" | "budgets" | "suppliers" | "categories" | "cash_journal" | "bank_journal" | "cheques" | "cash_notes" | "mission_notes" | "journal" | "validations" | "mine";

const TABS: { key: Tab; label: string; icon: typeof LayoutGrid }[] = [
  { key: "validations",       label: "Validations",      icon: ShieldCheck   },
  { key: "overview",          label: "Vue d'ensemble",   icon: LayoutGrid    },
  { key: "tuition",           label: "Paiements scolarité", icon: Wallet     },
  { key: "collections",       label: "Encaissements",    icon: HandCoins     },
  { key: "mine",              label: "Mes saisies",      icon: Inbox         },
  { key: "revenues",          label: "Recettes",         icon: TrendingUp    },
  { key: "invoices",          label: "Factures",         icon: FileText      },
  { key: "purchase_requests", label: "Demandes d'achat", icon: ClipboardList },
  { key: "purchases",         label: "Livraisons",       icon: Truck         },
  { key: "payments",          label: "Paiements",        icon: CreditCard    },
  { key: "inventory",         label: "Inventaire",       icon: Package       },
  { key: "locaux",            label: "Locaux",           icon: DoorClosed    },
  { key: "budgets",           label: "Budgets",          icon: PiggyBank     },
  { key: "suppliers",         label: "Fournisseurs",     icon: Building2     },
  { key: "categories",        label: "Catégories",       icon: Tags          },
  { key: "cash_journal",      label: "Journal de caisse", icon: Wallet       },
  { key: "bank_journal",      label: "Journal des comptes", icon: Landmark   },
  { key: "cheques",           label: "Chèques & virements", icon: ScrollText   },
  { key: "cash_notes",        label: "Notes de caisse",   icon: NotebookPen  },
  { key: "mission_notes",     label: "Frais de mission",  icon: Plane        },
  { key: "journal",           label: "Historique comptable", icon: History  },
];

// Onglets visibles par rôle.
//  - admin        : tout (dont Validations N+1)
//  - comptabilite (V1) : accès complet, identique à admin — même règle que
//    le reste du backend (can_access_accounting_full() = admin OU
//    comptabilite à égalité, cf. G2 du questionnaire des canaux).
//  - comptable (accountant) : lecture seule (données + calculs) — pas de CRUD transactionnel
//  - caissier   : saisie de scolarité + suivi de ses saisies
// Le journal des comptes (trésorerie : virements, OV, chèques) relève de
// l'administration et de la comptabilité — le caissier tient la caisse espèces.
const TABS_BY_ROLE: Record<"admin" | "comptabilite" | "validateur" | "accountant" | "cashier", Tab[]> = {
  // Validateur : uniquement ce qu'il a à trancher (lecture + décisions).
  validateur: ["validations", "tuition", "collections", "purchase_requests", "purchases", "cash_notes", "mission_notes"],
  admin: ["validations", "overview", "tuition", "collections", "revenues", "invoices", "purchase_requests", "purchases", "payments", "inventory", "locaux", "budgets", "suppliers", "categories", "cash_journal", "bank_journal", "cheques", "cash_notes", "mission_notes", "journal"],
  comptabilite: ["validations", "overview", "tuition", "collections", "revenues", "invoices", "purchase_requests", "purchases", "payments", "inventory", "locaux", "budgets", "suppliers", "categories", "cash_journal", "bank_journal", "cheques", "cash_notes", "mission_notes", "journal"],
  accountant: ["overview", "tuition", "collections", "purchase_requests", "cash_journal", "bank_journal", "cheques", "cash_notes", "mission_notes", "journal"],
  cashier: ["tuition", "collections", "purchase_requests", "cash_journal", "cash_notes", "mission_notes", "mine"],
};

function AccountingPage() {
  const { roles } = useAuth();
  const { tab: searchTab, scope } = Route.useSearch();
  const isAdmin = roles.includes("admin");
  // Aperçu admin : voir la page exactement comme la voit le comptable externe
  // (onglets limités, lecture seule) sans se déconnecter de son propre compte.
  const [previewAccountant, setPreviewAccountant] = useState(false);
  const role: "admin" | "comptabilite" | "validateur" | "accountant" | "cashier" =
    previewAccountant ? "accountant"
      : isAdmin ? "admin"
      : roles.includes("comptabilite") ? "comptabilite"
      : roles.includes("validateur") ? "validateur"
      : roles.includes("accountant") ? "accountant"
      : "cashier";
  const readOnly = role === "accountant";
  // Paiements scolarité : vue complète pour l'admin et le QHSE ; les autres
  // n'ont que l'encaissement (fiche « à payer » + élèves à relancer).
  const canViewTuitionFull = !previewAccountant && (roles.includes("admin") || roles.includes("validateur"));
  const visibleKeys = TABS_BY_ROLE[role];
  const visibleTabs = TABS.filter(t => visibleKeys.includes(t.key));
  const [tab, setTab] = useState<Tab>((searchTab as Tab) ?? visibleTabs[0]?.key ?? "tuition");
  // Les sous-liens de la barre latérale (Comptabilité) pointent tous vers cette
  // même route avec un ?tab= différent — sans remount, donc on resynchronise.
  useEffect(() => { if (searchTab) setTab(searchTab as Tab); }, [searchTab]);
  useUrlTab(tab); // F5 → reste sur le même onglet

  function togglePreview() {
    setPreviewAccountant(prev => {
      const next = !prev;
      const keys = TABS_BY_ROLE[next ? "accountant" : "admin"];
      if (!keys.includes(tab)) setTab(keys[0] as Tab);
      return next;
    });
  }

  const sub = role === "admin" || role === "comptabilite"
    ? "Demandes d'achat, livraisons, fournisseurs et suivi budgétaire — centralisés."
    : role === "validateur"
      ? "Validation des demandes d'achat, commandes, réceptions, avances et saisies soumises par l'équipe."
    : role === "accountant"
      ? "Consultation des données et calculs — lecture seule."
      : "Saisie des paiements de scolarité (soumis à validation) et suivi de vos saisies.";

  return (
    <div style={{ fontFamily: sans }}>
      <PageHead
        eyebrow={role === "accountant" ? "Espace comptable" : "Gestion administrative"}
        title="Comptabilité"
        sub={sub}
        actions={isAdmin ? (
          <button type="button" onClick={togglePreview} className="btn-c btn-c-ghost btn-c-sm">
            <Eye size={14} strokeWidth={1.7} />
            {previewAccountant ? "Quitter l'aperçu" : "Aperçu : Espace comptable"}
          </button>
        ) : undefined}
      />

      {previewAccountant && (
        <div className="dash-card" style={{ padding: "10px 16px", marginBottom: 18, display: "flex", alignItems: "center", gap: 10, background: "var(--pal-pale)" }}>
          <Eye size={15} strokeWidth={1.8} style={{ color: "var(--pal-primary-deep)", flexShrink: 0 }} />
          <span style={{ fontFamily: sans, fontSize: 12.5, color: "var(--pal-ink)" }}>
            Vous visualisez la page comme la voit le comptable externe — onglets limités, lecture seule (les boutons d'action de certains onglets restent visibles côté admin, mais toute écriture reste bloquée côté serveur pour ce rôle).
          </span>
        </div>
      )}

      <SegTabs items={visibleTabs} value={tab} onChange={k => setTab(k)} storageKey="comptabilite" />

      <div className="compta-pane" key={tab}>
        {tab === "validations"       && <AccountingValidations onNavigate={t => setTab(t as Tab)} />}
        {tab === "mine"              && <MySubmissions />}
        {tab === "overview"          && <AccountingOverview />}
        {tab === "tuition"           && (canViewTuitionFull
          ? <AccountingTuitionTracking readOnly={readOnly} />
          : <TuitionCollect canEnter={!readOnly} />)}
        {tab === "collections"       && <AccountingCollections />}
        {tab === "revenues"          && <AccountingRevenues key={scope ?? "all"} initialScope={scope} />}
        {tab === "invoices"          && <AccountingInvoices />}
        {tab === "purchase_requests" && <AccountingPurchaseRequests />}
        {tab === "purchases"         && <AccountingPurchases />}
        {tab === "payments"          && <AccountingPayments />}
        {tab === "inventory"         && <AccountingInventory />}
        {tab === "locaux"            && <AccountingLocaux />}
        {tab === "budgets"           && <AccountingBudgets />}
        {tab === "suppliers"         && <AccountingSuppliers />}
        {tab === "categories"        && <AccountingCategories />}
        {tab === "cash_journal"      && <AccountingCashJournal />}
        {tab === "bank_journal"      && <AccountingBankJournal />}
        {tab === "cheques"           && <AccountingCheques />}
        {tab === "cash_notes"        && <AccountingCashNotes />}
        {tab === "mission_notes"     && <AccountingMissionNotes />}
        {tab === "journal"           && <AccountingJournal />}
      </div>
    </div>
  );
}

