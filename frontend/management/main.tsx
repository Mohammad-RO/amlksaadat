import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ManagementApp } from "../src/ManagementApp";
import "../src/index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ManagementApp />
  </StrictMode>,
);
