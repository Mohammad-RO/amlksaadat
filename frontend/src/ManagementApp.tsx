import { useCallback, useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { currentSuperadminSession } from "./managementApi";
import { SuperAdminLoginPage } from "./pages/SuperAdminLoginPage";
import { SuperAdminPage } from "./pages/SuperAdminPage";

export function ManagementApp() {
  const [session, setSession] = useState<"checking" | "active" | "inactive">("checking");
  const signedOut = useCallback(() => setSession("inactive"), []);

  useEffect(() => {
    let active = true;
    currentSuperadminSession()
      .then(() => { if (active) setSession("active"); })
      .catch(() => { if (active) setSession("inactive"); });
    return () => { active = false; };
  }, []);

  if (session === "checking") {
    return <p role="status" className="px-6 py-10">در حال بررسی نشست مدیریت…</p>;
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={session === "active"
          ? <Navigate to="/" replace />
          : <SuperAdminLoginPage onLogin={() => setSession("active")} />} />
        <Route path="/" element={session === "active"
          ? <SuperAdminPage onSignedOut={signedOut} />
          : <Navigate to="/login" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
