// People & roles (DESIGN §17.3, task 4.4): people, groups, roles with role grants, and
// View as. The tab and the person chosen for View as live in the address, so "View as
// this person" from a person's panel is a plain link.
import {
  PageHeader,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@lumen/shared";
import { useNavigate, useSearch } from "@tanstack/react-router";

import { GroupsTab } from "./GroupsTab";
import { PeopleTab } from "./PeopleTab";
import { RolesTab } from "./RolesTab";
import { ViewAsTab } from "./ViewAsTab";

export type PeopleTabName = "people" | "groups" | "roles" | "view-as";

export const PEOPLE_TABS: PeopleTabName[] = [
  "people",
  "groups",
  "roles",
  "view-as",
];

export interface PeopleSearch {
  tab?: PeopleTabName;
  user?: string;
}

/** Reads `?tab=` and `?user=` from the address (unknown values are ignored). */
export function validatePeopleSearch(
  search: Record<string, unknown>,
): PeopleSearch {
  const tab = PEOPLE_TABS.find((name) => name === search.tab);
  return {
    tab,
    user: typeof search.user === "string" ? search.user : undefined,
  };
}

export function PeoplePage() {
  const search = useSearch({ from: "/portal/people" });
  const navigate = useNavigate({ from: "/portal/people" });
  const tab = search.tab ?? "people";

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="People & roles"
        description="Who can sign in, which groups and roles they have, and what they can find."
      />
      <Tabs
        value={tab}
        onValueChange={(value) =>
          void navigate({
            search: (previous) => ({
              ...previous,
              tab: value as PeopleTabName,
            }),
          })
        }
        className="w-full"
      >
        <TabsList aria-label="People and roles views">
          <TabsTrigger value="people">People</TabsTrigger>
          <TabsTrigger value="groups">Groups</TabsTrigger>
          <TabsTrigger value="roles">Roles</TabsTrigger>
          <TabsTrigger value="view-as">View as</TabsTrigger>
        </TabsList>
        <TabsContent value="people">
          <PeopleTab />
        </TabsContent>
        <TabsContent value="groups">
          <GroupsTab />
        </TabsContent>
        <TabsContent value="roles">
          <RolesTab />
        </TabsContent>
        <TabsContent value="view-as">
          <ViewAsTab
            userId={search.user}
            onUserChange={(user) =>
              void navigate({
                search: (previous) => ({ ...previous, user }),
              })
            }
          />
        </TabsContent>
      </Tabs>
    </div>
  );
}
