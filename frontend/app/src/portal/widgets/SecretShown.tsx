// A widget's signing secret, shown once (on create and on rotate, task 7.2/7.3): Lumen
// keeps it encrypted and never shows it again.
import { Button, Input, Label, toast } from "@lumen/shared";
import { Copy } from "lucide-react";

export function SecretShown({ secret }: { secret: string }) {
  async function copy() {
    try {
      await navigator.clipboard.writeText(secret);
      toast.success("Signing secret copied.");
    } catch {
      toast.error("Copying didn't work. Select the secret and copy it.");
    }
  }
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor="widget-secret">Signing secret</Label>
      <div className="flex gap-2">
        <Input
          id="widget-secret"
          readOnly
          value={secret}
          className="font-mono"
          onFocus={(event) => event.target.select()}
        />
        <Button type="button" variant="secondary" onClick={() => void copy()}>
          <Copy aria-hidden="true" />
          Copy
        </Button>
      </div>
      <p className="text-small text-warning-text" role="note">
        Copy it now and store it on the host app's server: Lumen shows it only
        this once. The host app signs its users' sign-in tokens with it. Never
        put it in a web page.
      </p>
    </div>
  );
}
