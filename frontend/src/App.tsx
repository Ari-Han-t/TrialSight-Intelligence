import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from "react-router";
import { Layout } from "./components/Layout";
import { Spinner } from "./components/ui";
import { AuthProvider, useAuth } from "./hooks/auth";
import { ProjectProvider } from "./hooks/project";
import { EffectSizes } from "./pages/EffectSizes";
import { EvidenceTablePage } from "./pages/EvidenceTable";
import { Library } from "./pages/Library";
import { Login } from "./pages/Login";
import { OAuthConsent } from "./pages/OAuthConsent";
import { Reports } from "./pages/Reports";
import { RiskOfBias } from "./pages/RiskOfBias";
import { Settings } from "./pages/Settings";
import { Workspace } from "./pages/Workspace";

/** Requires a signed-in user; sends everyone else to the sign-in page and back to where they were headed. */
function RequireAuth() {
  const { me, loading } = useAuth();
  const location = useLocation();
  if (loading)
    return (
      <div className="grid min-h-screen place-items-center">
        <Spinner label="Signing in" />
      </div>
    );
  if (!me) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  return <Outlet />;
}

function AppShell() {
  return (
    <ProjectProvider>
      <Layout />
    </ProjectProvider>
  );
}

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route element={<RequireAuth />}>
            <Route path="oauth/consent" element={<OAuthConsent />} />
            <Route element={<AppShell />}>
              <Route index element={<Library />} />
              <Route path="workspace" element={<Workspace />} />
              <Route path="evidence" element={<EvidenceTablePage />} />
              <Route path="risk-of-bias" element={<RiskOfBias />} />
              <Route path="effect-sizes" element={<EffectSizes />} />
              <Route path="reports" element={<Reports />} />
              <Route path="settings" element={<Settings />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Route>
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}
