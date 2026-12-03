# Deploy the CAM Tracking demo on Render

1. Push the branch that contains `render.yaml` to GitHub
   (`git push draken-backup <branch>`; Render reads from GitHub, not this machine).
2. Sign in at https://dashboard.render.com and connect your GitHub account.
3. Click **New + → Blueprint**. Select the CAM Tracking GitHub repository,
   then **Connect**. Select the branch containing `render.yaml`.
4. Keep the Blueprint path `render.yaml`. Name the Blueprint, review the
   `cam-tracking-demo` service and click **Deploy Blueprint** (or **Apply**).
5. Wait for the web service to show **Live**. Open its `onrender.com` URL.
   The landing page offers **Try the demo** and **Take the guided tour**.
6. Send that root URL to the boss. No PIN is needed; the demo account is admin.

The Blueprint selects Docker, the Free plan, `DEMO_MODE=true` and
`CAM_DB_PATH=/tmp/cam-demo.db`. Uvicorn listens on Render's `$PORT`.
There is no persistent disk: a deploy or service restart may restore the seed.

To restore the sample shop while exploring, click **Reset demo** in the header,
then **Reset demo** in the confirmation dialog. The landing page reloads;
choose either entry button again. All visitors share the same demo database.

For a local trial using the existing environment:

```bash
CAM_DB_PATH="$(mktemp /tmp/cam-demo-XXXXXX.db)" DEMO_MODE=true \
  /home/arlavale/Meta/projects/cam-storage/.venv/bin/python main.py
```

Open http://localhost:8000. The initially empty temporary database is seeded.
Omit `DEMO_MODE` for the normal PIN-protected kiosk root redirect.

Render's Free web services sleep after 15 minutes without traffic.
The next visit can take about a minute to wake the service; allow it to load
before demonstrating. This is normal on the Free plan.

References: [Blueprint setup](https://render.com/docs/infrastructure-as-code),
[Free service limits](https://render.com/docs/free).
