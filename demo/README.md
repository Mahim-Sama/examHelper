# Frontend demo

Plain HTML, CSS and JavaScript with no build step. It shows how a web app can use the v1 API.

**Quickest:** double-click `index.html`. It opens in your browser with sample data; no server needed.

**With your backend:** start it with `FAKE_SERVICES=true` (`uvicorn src.api.app:app`), then run this from the repository root:

```bash
python -m http.server 3000 --directory demo
```

Open **http://localhost:3000**. Use `localhost`, not `127.0.0.1`: the backend only accepts the first.

- **Backend running:** the demo uses the real API on port 8000. Click the student's name to switch test users. `new` shows the birth date screen.
- **No backend:** the demo uses sample data in the browser, which resets on reload. Add `?sample` to the address to force this.

| File | What it does |
|---|---|
| `app.js` | Screens and events |
| `api.js` | Calls to the backend, including streamed chat replies |
| `mock.js` | Sample data with the same functions as `api.js` |
| `credits/` | Return pages after checkout |

Not included: real login (Supabase) and the study planner, which the backend doesn't have yet.
