// OIDC sign-in settings (DESIGN §19.2, task 4.1): issuer, client ID and secret, and the
// claim that holds the person's groups. The client secret is stored encrypted and never
// shown again; leaving the field blank keeps the saved one.
import {
  ApiError,
  Button,
  Input,
  Label,
  Skeleton,
  Switch,
  api,
  call,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { type OidcSettings, oidcSettingsQuery } from "./queries";

export function OidcSettingsSection() {
  const settings = useQuery(oidcSettingsQuery);
  return (
    <section
      aria-labelledby="oidc-heading"
      className="flex flex-col gap-5 rounded-card border border-border bg-surface-raised p-6"
    >
      <div className="flex flex-col gap-1">
        <h2 id="oidc-heading" className="text-heading font-semibold">
          Sign-in with your company account (OIDC)
        </h2>
        <p className="text-small text-muted">
          Works with Entra ID, Okta, Keycloak, ADFS and Google. Groups in the
          sign-in token are copied to Lumen each time a person signs in.
        </p>
      </div>
      {settings.isPending && <Skeleton className="h-48" />}
      {settings.isError && (
        <p role="alert">
          OIDC settings could not be loaded. Refresh and try again.
        </p>
      )}
      {settings.data && <OidcForm saved={settings.data} />}
    </section>
  );
}

function OidcForm({ saved }: { saved: OidcSettings }) {
  const queryClient = useQueryClient();
  const [enabled, setEnabled] = useState(saved.enabled);
  const [issuer, setIssuer] = useState(saved.issuer);
  const [clientId, setClientId] = useState(saved.client_id);
  const [clientSecret, setClientSecret] = useState("");
  const [groupClaim, setGroupClaim] = useState(saved.group_claim);

  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/admin/settings/oidc", {
          body: {
            enabled,
            issuer,
            client_id: clientId,
            group_claim: groupClaim,
            ...(clientSecret ? { client_secret: clientSecret } : {}),
          },
        }),
      ),
    onSuccess: (result) => {
      setClientSecret("");
      queryClient.setQueryData(oidcSettingsQuery.queryKey, result);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <form className="flex flex-col gap-5" onSubmit={submit}>
      <div className="flex items-center gap-3">
        <Switch
          id="oidc-enabled"
          checked={enabled}
          onCheckedChange={setEnabled}
        />
        <Label htmlFor="oidc-enabled">
          Let people sign in with their company account
        </Label>
      </div>
      <div className="grid gap-5 md:grid-cols-2">
        <Field label="Issuer URL" htmlFor="oidc-issuer">
          <Input
            id="oidc-issuer"
            type="url"
            placeholder="https://login.example.com/realms/company"
            value={issuer}
            onChange={(event) => setIssuer(event.target.value)}
          />
        </Field>
        <Field label="Client ID" htmlFor="oidc-client-id">
          <Input
            id="oidc-client-id"
            value={clientId}
            onChange={(event) => setClientId(event.target.value)}
          />
        </Field>
        <Field label="Client secret" htmlFor="oidc-client-secret">
          <Input
            id="oidc-client-secret"
            type="password"
            autoComplete="new-password"
            placeholder={
              saved.has_client_secret ? "Saved. Leave blank to keep it." : ""
            }
            value={clientSecret}
            onChange={(event) => setClientSecret(event.target.value)}
          />
        </Field>
        <Field label="Group claim" htmlFor="oidc-group-claim">
          <Input
            id="oidc-group-claim"
            required
            value={groupClaim}
            onChange={(event) => setGroupClaim(event.target.value)}
          />
        </Field>
      </div>
      <p className="text-small text-muted">
        Usually <code>groups</code>. Entra ID sends group object IDs; for
        Keycloak realm roles use <code>realm_access.roles</code>.
      </p>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="oidc-redirect-uri">
          Redirect URI to register at your login provider
        </Label>
        <Input
          id="oidc-redirect-uri"
          readOnly
          value={saved.redirect_uri}
          onFocus={(event) => event.target.select()}
        />
      </div>
      {save.isError && (
        <p role="alert" className="text-small text-danger-text">
          {save.error instanceof ApiError
            ? save.error.message
            : "OIDC settings could not be saved. Try again."}
        </p>
      )}
      {save.isSuccess && (
        <p role="status" className="text-small text-muted">
          OIDC settings saved
        </p>
      )}
      <div>
        <Button type="submit" loading={save.isPending}>
          Save sign-in settings
        </Button>
      </div>
    </form>
  );
}

function Field({
  label,
  htmlFor,
  children,
}: {
  label: string;
  htmlFor: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
    </div>
  );
}
