#!/usr/bin/env bash
# Deploy Aurora to Google Cloud Run (builds the image with Cloud Build, stores secrets in Secret Manager,
# creates a Cloud Scheduler job that triggers the daily briefings).
#
#   PROJECT_ID=my-project REGION=europe-west1 ./deploy/cloudrun.sh
#
# Prerequisites: gcloud CLI logged in, billing enabled, and a Google OAuth *Web application* client
# (APIs & Services > Credentials). After the first deploy, add  <SERVICE_URL>/auth/callback  to the client's
# "Authorized redirect URIs", then run this script once more (it picks the URL up automatically).
# NOTE: this script has not been executed against a real Google Cloud project by the authors of this repo.
set -euo pipefail

: "${PROJECT_ID:?Set PROJECT_ID}"
REGION="${REGION:-europe-west1}"
SERVICE="${SERVICE:-aurora}"
REPO="${REPO:-aurora}"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/${SERVICE}:$(date +%Y%m%d-%H%M%S)"
: "${GOOGLE_CLIENT_ID:?Set GOOGLE_CLIENT_ID}"
: "${GOOGLE_CLIENT_SECRET:?Set GOOGLE_CLIENT_SECRET}"
ALLOWED_EMAILS="${ALLOWED_EMAILS:-}"
# Optional external database, e.g. Cloud SQL:  DATABASE_URL=postgresql+psycopg://user:pass@/aurora?host=/cloudsql/PROJECT:REGION:INSTANCE
# (build with WITH_POSTGRES=true).  Without it Aurora uses SQLite on the container's ephemeral disk - see README.
DATABASE_URL="${DATABASE_URL:-}"
CLOUDSQL_INSTANCE="${CLOUDSQL_INSTANCE:-}"
WITH_POSTGRES="${WITH_POSTGRES:-false}"

gcloud config set project "${PROJECT_ID}" >/dev/null
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com cloudscheduler.googleapis.com gmail.googleapis.com calendar-json.googleapis.com

gcloud artifacts repositories describe "${REPO}" --location "${REGION}" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "${REPO}" --repository-format docker --location "${REGION}"

upsert_secret() {  # name value
  if gcloud secrets describe "$1" >/dev/null 2>&1; then
    printf '%s' "$2" | gcloud secrets versions add "$1" --data-file=- >/dev/null
  else
    printf '%s' "$2" | gcloud secrets create "$1" --data-file=- --replication-policy=automatic >/dev/null
  fi
}
secret_exists() { gcloud secrets describe "$1" >/dev/null 2>&1; }

# Generated once, then reused (changing SECRET_KEY makes stored tokens unreadable)
secret_exists aurora-secret-key || upsert_secret aurora-secret-key "$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')"
secret_exists aurora-cron-secret || upsert_secret aurora-cron-secret "$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')"
upsert_secret aurora-google-client-secret "${GOOGLE_CLIENT_SECRET}"
[ -n "${DATABASE_URL}" ] && upsert_secret aurora-database-url "${DATABASE_URL}"

echo ">> Building ${IMAGE}"
gcloud builds submit --config deploy/cloudbuild.yaml \
  --substitutions "_IMAGE=${IMAGE},_WITH_POSTGRES=${WITH_POSTGRES}" .

PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')"
RUN_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
for s in aurora-secret-key aurora-cron-secret aurora-google-client-secret $([ -n "${DATABASE_URL}" ] && echo aurora-database-url); do
  gcloud secrets add-iam-policy-binding "$s" --member "serviceAccount:${RUN_SA}" \
    --role roles/secretmanager.secretAccessor >/dev/null
done

EXISTING_URL="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --format='value(status.url)' 2>/dev/null || true)"
SECRETS="SECRET_KEY=aurora-secret-key:latest,CRON_SECRET=aurora-cron-secret:latest,GOOGLE_CLIENT_SECRET=aurora-google-client-secret:latest"
[ -n "${DATABASE_URL}" ] && SECRETS="${SECRETS},DATABASE_URL=aurora-database-url:latest"
# "^@^" makes @ the delimiter, because ALLOWED_EMAILS itself contains commas
ENV_VARS="^@^GOOGLE_CLIENT_ID=${GOOGLE_CLIENT_ID}@ALLOWED_EMAILS=${ALLOWED_EMAILS}@PUBLIC_BASE_URL=${EXISTING_URL:-https://placeholder.invalid}"
EXTRA=()
[ -n "${CLOUDSQL_INSTANCE}" ] && EXTRA+=(--add-cloudsql-instances "${CLOUDSQL_INSTANCE}")

# --no-cpu-throttling: runs execute in a background thread after the HTTP response, so CPU must stay allocated.
# --max-instances 1 and --timeout 3600: one process owns the (SQLite) data; scheduled runs are synchronous requests.
gcloud run deploy "${SERVICE}" --image "${IMAGE}" --region "${REGION}" --allow-unauthenticated \
  --no-cpu-throttling --cpu 1 --memory 1Gi --min-instances 0 --max-instances 1 --timeout 3600 \
  --set-env-vars "${ENV_VARS}" --set-secrets "${SECRETS}" ${EXTRA[@]+"${EXTRA[@]}"}

URL="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --format='value(status.url)')"
if [ "${URL}" != "${EXISTING_URL}" ]; then
  gcloud run services update "${SERVICE}" --region "${REGION}" --update-env-vars "PUBLIC_BASE_URL=${URL}"
fi

# Hourly trigger: Aurora decides per user (time zone + chosen hour) whether a briefing is due.
CRON_SECRET_VALUE="$(gcloud secrets versions access latest --secret aurora-cron-secret)"
JOB_ARGS=(--location "${REGION}" --schedule "5 * * * *" --time-zone "Etc/UTC" --http-method POST
          --uri "${URL}/api/cron/run-due" --headers "X-Cron-Secret=${CRON_SECRET_VALUE}" --attempt-deadline 30m)
gcloud scheduler jobs describe aurora-run-due --location "${REGION}" >/dev/null 2>&1 \
  && gcloud scheduler jobs update http aurora-run-due "${JOB_ARGS[@]}" \
  || gcloud scheduler jobs create http aurora-run-due "${JOB_ARGS[@]}"

echo
echo "Deployed: ${URL}"
echo "Add this to your OAuth client's Authorized redirect URIs:  ${URL}/auth/callback"
