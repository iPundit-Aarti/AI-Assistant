import "@lumen/shared/styles.css";

import { TooltipProvider, setApiBase } from "@lumen/shared";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { basePath } from "./basePath";
import { makeRouter } from "./router";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false } },
});
// Under a path of another site (the portal's `/chatbot`), the pages and the API are there.
const base = basePath();
if (base) setApiBase(window.location.origin + base);
const router = makeRouter(queryClient, base);

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <RouterProvider router={router} />
      </TooltipProvider>
    </QueryClientProvider>
  </StrictMode>,
);
