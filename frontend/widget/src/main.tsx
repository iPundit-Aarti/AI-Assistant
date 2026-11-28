import "@lumen/shared/styles.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

createRoot(root).render(
  <StrictMode>
    <p className="p-4">Lumen widget</p>
  </StrictMode>,
);
