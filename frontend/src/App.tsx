import { BrowserRouter, Route, Routes } from "react-router-dom";
import { RequireRole } from "./auth";
import { AdminPage } from "./pages/AdminPage";
import { AgentPage } from "./pages/AgentPage";
import { LoginPage } from "./pages/LoginPage";

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<LoginPage />} />
        <Route
          path="/panel"
          element={
            <RequireRole role="agent">
              {(session) => <AgentPage name={session.name} officeName={session.office_name} />}
            </RequireRole>
          }
        />
        <Route
          path="/admin"
          element={
            <RequireRole role="admin">
              {(session) => <AdminPage officeName={session.name} descriptionTemplateEnabled={session.description_template_enabled} />}
            </RequireRole>
          }
        />
        <Route path="*" element={<LoginPage />} />
      </Routes>
    </BrowserRouter>
  );
}
