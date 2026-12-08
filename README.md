VOIDX - Python hosting panel

Deploy on a host that keeps processes running: Railway, Render or Koyeb (Dockerfile included). Vercel cannot run it.

Environment variables
  SECRET_KEY      long random text (required)
  ADMIN_USER / ADMIN_PASS   creates the admin account
  ALLOW_REGISTER  1 = public signup (default), 0 = closed
  DATA_DIR        persistent folder, default /data in Docker
  DATABASE_URL    optional Postgres for accounts (projects still need the disk)
  PORT            set by the platform

Persistent storage: mount a volume/disk at /data, otherwise projects and accounts are lost on every redeploy.

Railway: New Project > Deploy from GitHub, add a Volume mounted at /data, set the variables, Settings > Networking > Generate Domain.
Render: New > Blueprint (uses render.yaml) or Web Service with Docker. Disk requires a paid plan.
Koyeb: Create Service > GitHub > Dockerfile builder, expose port 8080, health check /health, attach a Volume at /data (paid).
Keep-alive URL for uptime monitors: /health
