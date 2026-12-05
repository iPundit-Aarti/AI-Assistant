# Signing users in to the Lumen widget

This page is for the developers of a web app (the **host app**) that embeds Lumen's
chat widget. It explains how the host app tells Lumen who its user is (DESIGN §16.2).

## How it works

1. An admin creates a widget in Lumen (Portal > Widget, or `POST /api/admin/widgets`)
   with the sites that may show it, for example `https://intranet.example.com`. Lumen
   shows the widget's **signing secret once**. Keep it on the host app's **server**, like
   a password. Never put it in the page.
2. The host page adds the widget:

   ```html
   <script src="https://lumen.example.com/widget/lumen.js" defer></script>
   <lumen-chat widget-id="WIDGET-ID" token-url="/api/lumen-token"></lumen-chat>
   ```

3. The widget calls `token-url` on the host app (with the host app's own cookies). The
   host app checks who is signed in and answers with a short-lived signed token:

   ```json
   { "token": "<signed JWT>" }
   ```

   Answer `401` when nobody is signed in; the widget then says "Sign in to this site to
   ask questions."
4. The widget sends the token to Lumen, which checks it and starts a 30-minute widget
   session. The widget asks `token-url` for a new token before the session ends.

## The token

A JWT signed with **HS256** and the widget's signing secret:

| Claim | Value |
|---|---|
| `iss` | The widget ID |
| `sub` | The user's email address (the same as in Lumen) |
| `name` | The user's display name (optional; used when Lumen creates the user) |
| `exp` | Now + 300 seconds. Tokens valid for longer than 5 minutes are refused. |
| `jti` | A new random value for every token. Each token works only once. |

Lumen refuses a token when it is expired, used before, signed with another secret or
algorithm, issued for another widget, sent from a site that isn't in the widget's list,
or names a person who is suspended or unknown. The widget can create unknown people on
first use if an admin switches that on; they start without any roles.

**Roles and groups never come from the token.** Lumen ignores any other claims (for
example `"groups": ["admin"]`). What a person may read comes only from Lumen's own data:
the login provider, SCIM and the portal.

Widgets can also allow **anonymous visitors**. Leave out `token-url`; visitors then see
only documents marked `public`.

## Examples

Each example is the host app's `token-url` endpoint. `currentUser` stands for however
the host app knows who is signed in. Read the secret and the widget ID from the host
app's configuration, never from the page.

### Node.js (Express, `jsonwebtoken`)

```js
import crypto from "node:crypto";
import jwt from "jsonwebtoken";

app.get("/api/lumen-token", (req, res) => {
  const user = req.currentUser;
  if (!user) return res.status(401).json({ error: "not signed in" });
  const token = jwt.sign(
    {
      iss: process.env.LUMEN_WIDGET_ID,
      sub: user.email,
      name: user.displayName,
      jti: crypto.randomUUID(),
    },
    process.env.LUMEN_WIDGET_SECRET,
    { algorithm: "HS256", expiresIn: 300 },
  );
  res.set("Cache-Control", "no-store").json({ token });
});
```

### Python (Flask, `PyJWT`)

```python
import os
import time
import uuid

import jwt
from flask import Flask, g, jsonify

app = Flask(__name__)


@app.get("/api/lumen-token")
def lumen_token():
    user = g.get("current_user")
    if user is None:
        return jsonify(error="not signed in"), 401
    now = int(time.time())
    token = jwt.encode(
        {
            "iss": os.environ["LUMEN_WIDGET_ID"],
            "sub": user.email,
            "name": user.display_name,
            "exp": now + 300,
            "jti": uuid.uuid4().hex,
        },
        os.environ["LUMEN_WIDGET_SECRET"],
        algorithm="HS256",
    )
    response = jsonify(token=token)
    response.headers["Cache-Control"] = "no-store"
    return response
```

### Java (Spring, `com.auth0:java-jwt`)

```java
import com.auth0.jwt.JWT;
import com.auth0.jwt.algorithms.Algorithm;
import java.time.Instant;
import java.util.Map;
import java.util.UUID;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
class LumenTokenController {
    private final String widgetId = System.getenv("LUMEN_WIDGET_ID");
    private final Algorithm algorithm = Algorithm.HMAC256(System.getenv("LUMEN_WIDGET_SECRET"));

    @GetMapping("/api/lumen-token")
    ResponseEntity<Map<String, String>> token(CurrentUser user) {
        if (user == null) {
            return ResponseEntity.status(401).build();
        }
        String token = JWT.create()
                .withIssuer(widgetId)
                .withSubject(user.email())
                .withClaim("name", user.displayName())
                .withExpiresAt(Instant.now().plusSeconds(300))
                .withJWTId(UUID.randomUUID().toString())
                .sign(algorithm);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(Map.of("token", token));
    }
}
```

### C# (ASP.NET Core, `System.IdentityModel.Tokens.Jwt`)

```csharp
using System.IdentityModel.Tokens.Jwt;
using System.Security.Claims;
using System.Text;
using Microsoft.IdentityModel.Tokens;

app.MapGet("/api/lumen-token", (HttpContext http, IConfiguration config) =>
{
    var user = http.User;
    if (user.Identity?.IsAuthenticated != true)
    {
        return Results.Unauthorized();
    }
    var key = new SymmetricSecurityKey(Encoding.UTF8.GetBytes(config["Lumen:WidgetSecret"]!));
    var token = new JwtSecurityToken(
        issuer: config["Lumen:WidgetId"],
        claims: new[]
        {
            new Claim(JwtRegisteredClaimNames.Sub, user.FindFirstValue(ClaimTypes.Email)!),
            new Claim("name", user.FindFirstValue(ClaimTypes.Name) ?? ""),
            new Claim(JwtRegisteredClaimNames.Jti, Guid.NewGuid().ToString()),
        },
        expires: DateTime.UtcNow.AddSeconds(300),
        signingCredentials: new SigningCredentials(key, SecurityAlgorithms.HmacSha256));
    http.Response.Headers.CacheControl = "no-store";
    return Results.Ok(new { token = new JwtSecurityTokenHandler().WriteToken(token) });
});
```

## Checking your setup

- The page's site must be in the widget's list exactly as the browser sends it
  (`https://intranet.example.com`, with a port only when it isn't the default).
- Keep the host's and Lumen's clocks right: Lumen allows 30 seconds of difference.
- Rotating the secret in the portal refuses tokens signed with the old one at once.
  Update the host app's configuration at the same time.
