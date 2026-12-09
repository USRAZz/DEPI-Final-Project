import type { ReactElement } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Loading } from "../shared/ui";
import { AuthProvider, useAuth } from "./auth";
import { LanguageProvider } from "./i18n";
import { ChatProvider } from "../features/agent-chat/chatSession";
import { Layout } from "./Layout";
import { ThemeProvider } from "./theme";
import { Forbidden, NotFound } from "./placeholders";
import type { FeatureRoute } from "./types";

// Auto-discovers every features/*/routes.tsx, so nobody edits a central routes file.
const modules = import.meta.glob<{ routes: FeatureRoute[] }>("../features/*/routes.tsx", { eager: true });
export const routes: FeatureRoute[] = Object.values(modules).flatMap((m) => m.routes);

function RequireAuth({ route, children }: { route: FeatureRoute; children: ReactElement }) {
  const auth = useAuth();
  const location = useLocation();
  if (auth.status === "loading") return <main className="page"><Loading /></main>;
  if (auth.status === "signed-out") return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (route.roles && !route.roles.includes(auth.user.role)) return <Forbidden />;
  return children;
}

function PublicOnly({ children }: { children: ReactElement }) {
  const auth = useAuth();
  const location = useLocation();
  if (auth.status === "signed-in") {
    const from = (location.state as { from?: string } | null)?.from;
    return <Navigate to={from && from !== "/login" ? from : "/"} replace />;
  }
  return children;
}

export function AppRoutes() {
  const shellRoutes = routes.filter((r) => !r.public);
  return (
    <Routes>
      {routes.filter((r) => r.public).map((r) => (
        <Route key={r.path} path={r.path} element={<PublicOnly>{r.element}</PublicOnly>} />
      ))}
      <Route element={<Layout routes={shellRoutes} />}>
        {shellRoutes.map((r) => (
          <Route key={r.path} path={r.path} element={<RequireAuth route={r}>{r.element}</RequireAuth>} />
        ))}
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <ThemeProvider>
      <LanguageProvider>
        <AuthProvider>
          <ChatProvider>
            <BrowserRouter>
              <AppRoutes />
            </BrowserRouter>
          </ChatProvider>
        </AuthProvider>
      </LanguageProvider>
    </ThemeProvider>
  );
}
