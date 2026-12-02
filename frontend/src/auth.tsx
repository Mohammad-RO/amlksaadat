import { ReactNode, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { clearToken, currentSession, token } from "./api";
import type { Role, Session } from "./types";

export function RequireRole({ role, children }: { role: Role; children: (session: Session) => ReactNode }) {
  const [state, setState] = useState<Session | "checking" | "no">("checking");

  useEffect(() => {
    if (!token()) {
      setState("no");
      return;
    }
    let active = true;
    currentSession()
      .then((session) => {
        if (active) setState(session.role === role ? session : "no");
      })
      .catch(() => {
        if (!active) return;
        clearToken();
        setState("no");
      });
    return () => { active = false; };
  }, [role]);

  if (state === "checking") {
    return <p className="px-6 py-10 text-sm text-ink/60">در حال بررسی ورود...</p>;
  }
  if (state === "no") return <Navigate to="/" replace />;
  return children(state);
}
