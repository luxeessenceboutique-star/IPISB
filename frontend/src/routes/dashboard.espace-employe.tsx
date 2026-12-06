import { createFileRoute, redirect } from "@tanstack/react-router";
import { supabase } from "@/integrations/supabase/client";
import { EmployeeSpace } from "@/components/portal/EmployeeSpace";

// Espace employé (libre-service RH) : chacun y gère SES congés, documents,
// demandes et formations. Ouvert à tout le personnel connecté ; l'API
// (/api/portal) ne renvoie jamais que les données de l'utilisateur.
export const Route = createFileRoute("/dashboard/espace-employe")({
  validateSearch: (s: Record<string, unknown>) => ({
    tab: typeof s.tab === "string" ? s.tab : undefined,
  }),
  beforeLoad: async () => {
    const { data } = await supabase.auth.getSession();
    if (!data.session) throw redirect({ to: "/auth" });
  },
  component: EmployeeSpacePage,
});

function EmployeeSpacePage() {
  const { tab } = Route.useSearch();
  return <EmployeeSpace initialTab={tab} />;
}
