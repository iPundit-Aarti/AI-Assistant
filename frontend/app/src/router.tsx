// Routes (task 2.4): /login, /portal/* (signed-in admins), /chat (everyone signed in,
// task 6.1), /agent (the agent console, task 10.3) and /dev/ui (component gallery,
// development builds only). "/" opens the portal for admins, the agent console for
// agents and the chat for everyone else. /me is the person's own settings (task 9.1).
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
import { AgentPage } from "./agent/AgentPage";
import { ChatLayout, ConversationPage, NewChatPage } from "./chat/ChatPage";
import { LoginPage } from "./pages/LoginPage";
import { MePage } from "./me/MePage";
import { PortalLayout } from "./portal/PortalLayout";
import { HomePage } from "./portal/HomePage";
import { NotFoundPage, PortalNotFound } from "./portal/pages";
import { AddSourcePage } from "./portal/sources/AddSourcePage";
import { SourcePage } from "./portal/sources/SourcePage";
import { SourcesPage } from "./portal/sources/SourcesPage";
import { DocumentsPage } from "./portal/documents/DocumentsPage";
import { DocumentPage } from "./portal/documents/DocumentPage";
import { DatasetsPage } from "./portal/datasets/DatasetsPage";
import { ReviewPage } from "./portal/review/ReviewPage";
import { PeoplePage, validatePeopleSearch } from "./portal/people/PeoplePage";
import { SettingsPage } from "./portal/SettingsPage";
import { ModelsPage } from "./portal/ai-models/ModelsPage";
import { AuditPage } from "./portal/audit/AuditPage";
import { HandoverPage } from "./portal/handover/HandoverPage";
import { WidgetPage } from "./portal/widgets/WidgetPage";
import { WidgetsPage } from "./portal/widgets/WidgetsPage";
import { ToolsPage } from "./portal/tools/ToolsPage";
import { WebProvidersPage } from "./portal/web-providers/WebProvidersPage";

const rootRoute = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  // Each screen places its own <Toaster /> (one per page: the gallery has its own).
  component: () => <Outlet />,
  notFoundComponent: NotFoundPage,
});

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  beforeLoad: async ({ context }) => {
    const me = await context.queryClient.ensureQueryData(meQuery);
    if (!me) throw redirect({ to: "/login", search: {} });
    throw redirect({
      to: me.user.is_admin ? "/portal" : me.user.is_agent ? "/agent" : "/chat",
    });
  },
});

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/login",
  validateSearch: (
    search: Record<string, unknown>,
  ): { redirect?: string; error?: string } => ({
    redirect: typeof search.redirect === "string" ? search.redirect : undefined,
    // Set by the OIDC callback when signing in with the company account failed.
    error: typeof search.error === "string" ? search.error : undefined,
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

const chatRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/chat",
  // Signed-out people are sent to sign in, then back to the conversation they asked for.
  beforeLoad: async ({ context, location }) => {
    const me = await context.queryClient.ensureQueryData(meQuery);
    if (!me)
      throw redirect({ to: "/login", search: { redirect: location.href } });
    return { me };
  },
  component: ChatLayout,
});

// The person's own settings (task 9.1): memory choices, memories, their data.
const meRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/me",
  beforeLoad: async ({ context, location }) => {
    const me = await context.queryClient.ensureQueryData(meQuery);
    if (!me)
      throw redirect({ to: "/login", search: { redirect: location.href } });
    return { me };
  },
  component: MePage,
});

const agentRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/agent",
  validateSearch: (search: Record<string, unknown>): { c?: string } => ({
    c: typeof search.c === "string" ? search.c : undefined,
  }),
  // Signed-out people are sent to sign in, then back here.
  beforeLoad: async ({ context, location }) => {
    const me = await context.queryClient.ensureQueryData(meQuery);
    if (!me)
      throw redirect({ to: "/login", search: { redirect: location.href } });
    return { me };
  },
  component: AgentPage,
});

const newChatRoute = createRoute({
  getParentRoute: () => chatRoute,
  path: "/",
  component: NewChatPage,
});

const conversationRoute = createRoute({
  getParentRoute: () => chatRoute,
  path: "/$conversationId",
  component: ConversationPage,
});

const portalHomeRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/",
  component: HomePage,
});

const sourcesRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/sources",
  component: SourcesPage,
});

const addSourceRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/sources/new",
  component: AddSourcePage,
});

const sourceRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/sources/$sourceId",
  component: SourcePage,
});

const documentsRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/documents",
  component: DocumentsPage,
});

const documentRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/documents/$documentId",
  component: DocumentPage,
});

const reviewRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/review",
  component: ReviewPage,
});

const peopleRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/people",
  validateSearch: validatePeopleSearch,
  component: PeoplePage,
});

const datasetsRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/datasets",
  component: DatasetsPage,
});

const modelsRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/models",
  component: ModelsPage,
});

const webProvidersRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/web-search",
  component: WebProvidersPage,
});

const toolsRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/tools",
  component: ToolsPage,
});

const widgetsRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/widget",
  component: WidgetsPage,
});

const widgetRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/widget/$widgetId",
  component: WidgetPage,
});

const handoverRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/handover",
  component: HandoverPage,
});

const auditRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/audit",
  component: AuditPage,
});

const settingsRoute = createRoute({
  getParentRoute: () => portalRoute,
  path: "/settings",
  component: SettingsPage,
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
  chatRoute.addChildren([newChatRoute, conversationRoute]),
  agentRoute,
  meRoute,
  portalRoute.addChildren([
    portalHomeRoute,
    sourcesRoute,
    addSourceRoute,
    sourceRoute,
    documentsRoute,
    documentRoute,
    reviewRoute,
    peopleRoute,
    datasetsRoute,
    modelsRoute,
    webProvidersRoute,
    toolsRoute,
    widgetsRoute,
    widgetRoute,
    handoverRoute,
    auditRoute,
    settingsRoute,
    portalNotFoundRoute,
  ]),
  ...devRoutes,
]);

/** The app's router; `basepath` is the path Lumen is published under ("" at the root). */
export function makeRouter(queryClient: QueryClient, basepath = "") {
  const router = createRouter({
    routeTree,
    context: { queryClient },
    basepath: basepath || "/",
  });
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
