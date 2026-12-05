// AI models (DESIGN §12, §17.3, task 6.2): profiles (which models answer, the Test
// button, the default), providers (where the models run, with credentials) and usage.
import {
  PageHeader,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@lumen/shared";
import { useState } from "react";

import { ProfilesTab } from "./ProfilesTab";
import { ProvidersTab } from "./ProvidersTab";
import { UsageTab } from "./UsageTab";

export function ModelsPage() {
  const [tab, setTab] = useState("profiles");
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="AI models"
        description="Where the AI models run, which ones answer questions, and what they cost."
      />
      <Tabs value={tab} onValueChange={setTab} className="w-full">
        <TabsList aria-label="AI model views">
          <TabsTrigger value="profiles">Profiles</TabsTrigger>
          <TabsTrigger value="providers">Providers</TabsTrigger>
          <TabsTrigger value="usage">Usage and cost</TabsTrigger>
        </TabsList>
        <TabsContent value="profiles">
          <ProfilesTab onAddProvider={() => setTab("providers")} />
        </TabsContent>
        <TabsContent value="providers">
          <ProvidersTab />
        </TabsContent>
        <TabsContent value="usage">
          <UsageTab />
        </TabsContent>
      </Tabs>
    </div>
  );
}
