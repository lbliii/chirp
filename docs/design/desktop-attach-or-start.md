# Desktop attach-or-start

Status: design for [chirp#1112](https://github.com/lbliii/chirp/issues/1112).
Not implemented. The API decides process lifetime, credentials, and which
window a second launch focuses. [pounce#332](https://github.com/lbliii/pounce/issues/332)
(embedded mode) and [chirp#1107](https://github.com/lbliii/chirp/issues/1107)
(single-instance and clean shutdown) are still open, and this design sits
on both.

Companion: [pounce#334](https://github.com/lbliii/pounce/issues/334), peer
credentials on Unix sockets. That issue stays exploratory. This design
does not require it.

## What the code does now

`prototypes/chirp_desktop/chirp_desktop/session.py` `serve_window` starts
one Pounce `Server` on a daemon thread inside the window process and stops
it when the window context ends. `host.py` `open_window` can attach to an
existing HTTP loopback URL. [chirp#1110](https://github.com/lbliii/chirp/issues/1110)
tightened that URL check (loopback only, no credentials) and let the caller
pass `window_context`. It did not add a process that outlives the window,
a client id, or a ticket. Nothing in Chirp starts a service that outlives
the window.

[chirp#1107](https://github.com/lbliii/chirp/issues/1107) plans a
single-instance guard and a clean shutdown. That is the right default for
an editor-style app and the wrong default for a service that a CLI and an
agent also use. The policy has to be explicit so #1107 is not overwritten
by this issue.

Sunwell already built the missing half, privately, in `sunwell/service.py`
and `sunwell/desktop.py`:

- a detached child (`sunwell service serve`, or the frozen executable with
  `--service`)
- `fcntl.flock` around startup
- `service.json` (port, pid, token) in a `0700` directory
- a challenge/response health proof before the token is trusted
- an ASGI check of `Host`, `Origin`, and `Sec-Fetch-Site`
- one bearer token for every non-browser client
- one shared HttpOnly cookie, minted from a single-use launch ticket
- drain on `pounce.worker.draining`

Two gaps matter more than the missing helper:

1. Every window shares one cookie. There is no client id, no list, and no
   way to revoke one window without revoking the CLI.
2. The last window owns the process. Closing it stops the CLI and any
   agent with it.

Copying Sunwell's file into Chirp as a public module, unchanged, would
publish the shared-cookie model. The public API should take the lock,
descriptor, and health proof, and replace the shared cookie.

## API

```text
connect(app_id, data_dir, *, policy) -> Service
Service.url, Service.issue_ticket(...), Service.close()
```

`policy` is two choices, not a pile of flags:

| Field | Values | Meaning |
| --- | --- | --- |
| `instance` | `single_window` (default), `multi_window` | `single_window` focuses the existing window and exits, which is the #1107 behavior. `multi_window` opens another window on the same service. |
| `lifetime` | `quit_with_last_window` (default), `until_stop` | `until_stop` keeps the process while a CLI or agent client is connected, and after the last window closes, until `Service.close` or an idle timeout. |

Default is today's prototype: one window, process dies with it. Sunwell
opts into `multi_window` and `until_stop`.

`connect` returns only after the health proof succeeds. Two processes
racing `connect` start one child. A `service.json` whose pid is dead, or
whose proof fails, is replaced. The descriptor directory is `0700`, the
file is `0600`.

### Clients

`issue_ticket(kind, label) -> str` returns a single-use ticket, 30 seconds,
capped pending set. `kind` is `window`, `cli`, or `agent`.

- A window ticket redeems to its own HttpOnly `SameSite=Strict` cookie.
  Cookies are not shared across windows.
- A `cli` or `agent` ticket redeems to a bearer token scoped to that
  client. The token is not the descriptor token. The descriptor token is
  only for the process that called `connect` (the app itself).
- `GET /_chirp/clients` lists id, kind, label, and age. Revoke by id.
  Revocation does not drop the others.
- Audit events carry the client id. The ASGI scope key is
  `chirp.client`, set by Chirp's middleware, not by Pounce.

Pounce peer credentials ([pounce#334](https://github.com/lbliii/pounce/issues/334))
can later satisfy `kind="cli"` for a same-user Unix socket with no token
file. The web view still needs the loopback ticket, because it loads an
HTTP URL. Do not block this API on peer credentials.

### Gatekeeper

Chirp ships the middleware. Apps stop copying Sunwell's checks.

Reject:

- `Host` other than the bound loopback authority
- `Origin` other than that authority on unsafe methods
- `Sec-Fetch-Site` of `cross-site`
- a ticket that is expired, already redeemed, or redeemed as the wrong kind
- a bearer token whose client was revoked

Browser clients use the cookie. CLI and agent clients use the bearer
token. A browser request with the bearer token is rejected, and a CLI
request with the cookie is rejected. That is what makes revocation of one
kind leave the other working.

### Frozen app

`chirp desktop build` records the `--service` re-exec convention: the
frozen executable with `--service` runs the service and does not open a
window. App `main()` does not grow a custom branch for that.
[chirp#1108](https://github.com/lbliii/chirp/issues/1108) is where the
frozen smoke test lives; this design only says the smoke must open two
clients against one process.

Sunwell deletes `sunwell/service.py`'s lock, descriptor, and gatekeeper
only after this API is in a released `bengal-chirp-desktop`. That deletion
is a Sunwell follow-up, not part of the Chirp PR.

## Tests

- Two windows and one CLI client, one process. Close one window: the other
  window, the CLI, and the process stay up under `until_stop`.
- `single_window`: a second launch focuses the first and exits.
- Two concurrent `connect` calls: one pid. A stale descriptor from a dead
  pid is replaced.
- Negative tests for Host, Origin, Sec-Fetch-Site, reused ticket, expired
  ticket, and a token presented as a cookie.
- Revoke the CLI client: the window still loads.

## Not in this issue

Pounce embedded mode's ready signal (#332), peer credentials (#334), and
the offline asset bundle ([chirp#1103](https://github.com/lbliii/chirp/issues/1103)).
`connect` may keep using `Server` on a thread until #332 lands; the public
type is `Service`, so the thread can be replaced without an app change.
