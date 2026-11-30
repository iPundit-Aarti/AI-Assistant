import "@lumen/shared/styles.css";

import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

// The component gallery exists only in development builds (task 2.3); the router
// arrives with the app shell in task 2.4.
const UiGallery =
  import.meta.env.DEV && location.pathname.startsWith("/dev/ui")
    ? lazy(() => import("./dev/UiGallery"))
    : null;

createRoot(root).render(
  <StrictMode>
    {UiGallery ? (
      <Suspense
        fallback={<p className="p-4">Loading the component gallery…</p>}
      >
        <UiGallery />
      </Suspense>
    ) : (
      <p className="p-4">Lumen</p>
    )}
  </StrictMode>,
);
