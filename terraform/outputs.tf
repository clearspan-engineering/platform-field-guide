output "bucket" {
  value = google_storage_bucket.site.name
}

# Workload Identity annotations for deploy/k8s/overlays/<env>/kustomization.yaml
output "collector_service_account" {
  value = google_service_account.collector.email
}

output "site_service_account" {
  value = google_service_account.site.email
}
