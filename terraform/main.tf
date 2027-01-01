# Field Guide: the GCP side. Everything that runs is in GKE (deploy/k8s):
#   CronJob   field-guide-collector  writes the site + JSON to the bucket (collector GSA, org read roles)
#   Deployment field-guide-site      serves it from the bucket (site GSA, read-only)
# Both authenticate with Workload Identity, so there are no keys. Schedule, retries, probes and alerts live in deploy/k8s.
# NOT APPLIED YET. Review, then move into the platform Terraform/Harness flow rather than applying by hand.
# The org-level IAM bindings need an org admin.

terraform {
  required_version = ">= 1.6"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 8.10" }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  wi_pool = "${coalesce(var.gke_project_id, var.project_id)}.svc.id.goog"
}

# ------------------------------------------------------------------ APIs
# Only what this project itself needs:
#   cloudasset  org-scope Asset Inventory search is billed to the caller's project
#   storage     the site bucket
#   iam         the two GSAs and their Workload Identity bindings
# Not here on purpose: Functions / Redis / SQL Admin / Compute / Container. The collector's detail calls name the
# project they read (projects/<team-project>/...), and those projects already have the API on. If that ever
# isn't true, the run reports "N detail lookups failed" and the site shows a partial-data banner.
resource "google_project_service" "apis" {
  for_each           = toset(["cloudasset.googleapis.com", "storage.googleapis.com", "iam.googleapis.com"])
  service            = each.value
  disable_on_destroy = false
}

# ------------------------------------------------------------------ storage (the site lives here)
resource "google_storage_bucket" "site" {
  name                        = var.bucket_name
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  versioning { enabled = true }

  lifecycle_rule {
    condition {
      age            = 400
      matches_prefix = ["data/history/", "data/diffs/", "data/rejected/"]
    }
    action { type = "Delete" }
  }
  # latest.json, diff.json, pages and the PNG are overwritten daily; versioning would keep every old copy forever
  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 30
      with_state                 = "ARCHIVED"
    }
    action { type = "Delete" }
  }
  depends_on = [google_project_service.apis]
}

# ------------------------------------------------------------------ collector (CronJob)
resource "google_service_account" "collector" {
  account_id   = "field-guide-collector"
  display_name = "Field Guide daily collector"
}

resource "google_service_account_iam_member" "collector_wi" {
  service_account_id = google_service_account.collector.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${local.wi_pool}[${var.k8s_namespace}/${var.k8s_collector_sa}]"
}

resource "google_storage_bucket_iam_member" "collector_write" {
  bucket = google_storage_bucket.site.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.collector.email}"
}

# Read-only inventory access across the org. Cloud Asset Viewer covers the asset searches
# (including k8s namespaces/workloads); the rest cover the "describe" calls: functions, Redis and SQL details,
# Shared VPC host firewall rules and GKE node pool network tags (who can reach the ingress gateways).
resource "google_organization_iam_member" "collector_org" {
  for_each = toset([
    "roles/cloudasset.viewer",
    "roles/cloudfunctions.viewer",
    "roles/redis.viewer",
    "roles/cloudsql.viewer",
    "roles/compute.networkViewer",
    "roles/container.clusterViewer",
  ])
  org_id = var.org_id
  role   = each.value
  member = "serviceAccount:${google_service_account.collector.email}"
}

# ------------------------------------------------------------------ site (Deployment): read-only on the bucket
resource "google_service_account" "site" {
  account_id   = "field-guide-site"
  display_name = "Field Guide site (read-only)"
}

resource "google_service_account_iam_member" "site_wi" {
  service_account_id = google_service_account.site.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${local.wi_pool}[${var.k8s_namespace}/${var.k8s_site_sa}]"
}

resource "google_storage_bucket_iam_member" "site_read" {
  bucket = google_storage_bucket.site.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.site.email}"
}
