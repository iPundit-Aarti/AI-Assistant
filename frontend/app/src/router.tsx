// Routes (task 2.4): /login, /portal/* (signed-in admins), and /dev/ui (component
// gallery, development builds only). Chat (/chat), the agent console (/agent) and
// personal settings (/me) come with later tasks (DESIGN §1).
import { onUnauthorized } from "@lumen/shared";
import type { QueryClient } from "@tanstack/react-query";
import {
  Outlet,
  createRootRouteWithContext,
  createRoute,
  createRouter,
  lazyRouteComponent,
  redirect,
} from "@tanstack/react-router";

import { meQuery } from "./auth";
import { LoginPage } from "./pages/LoginPage";
import { PortalLayout } from "./portal/PortalLayout";
import { HomePage, NotFoundPage, PortalNotFound } from "./portal/pages";

const rootRoute = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  // Each screen places its own <Toaster /> (one per page: the gallery has its own).
  component: () => <Outlet />,
  notFoundComponent: NotFoundPage,
});

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  beforeLoad: () => {
    throw redirect({ to: "/portal" });
  },
});

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/login",
  validateSearch: (search: Record<string, unknown>): { redirect?: string } => ({
    redirect: typeof search.redirect === "string" ? search.redirect : undefined,
  }),
  component: LoginPage,
});

const portalRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/portal",
  // Signed-out people are sent to sign in, then back to the page they asked for.
  beforeLoad: async ({ context, location }) => {
    const me = await context.queryClient.ensureQueryData(meQuery);
    if (!me)
      throw redirect({ to: "/login", search: { redirect: location.href } });
    return { me };
  },
  component: PortalLayout,
});

const portalHomeRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/",
  component: HomePage,
});

const portalNotFoundRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "$",
  component: PortalNotFound,
});

const devRoutes = import.meta.env.DEV
  ? [
      createRoute({
        getParentRoute: () => rootRoute,
        path: "/dev/ui",
        component: lazyRouteComponent(() => import("./dev/UiGallery")),
      }),
    ]
  : [];

const routeTree = rootRoute.addChildren([
  indexRoute,
  loginRoute,
  portalRoute.addChildren([portalHomeRoute, portalNotFoundRoute]),
  ...devRoutes,
]);

export function makeRouter(queryClient: QueryClient) {
  const router = createRouter({ routeTree, context: { queryClient } });
  // A request finding the session ended (401) sends the person to sign in.
  onUnauthorized(() => {
    queryClient.setQueryData(meQuery.queryKey, null);
    void router.navigate({
      to: "/login",
      search: { redirect: router.state.location.href },
    });
  });
  return router;
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
