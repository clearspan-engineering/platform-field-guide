variable "project_id" {
  description = "Project that owns the bucket and the two GSAs (e.g. my-platform-project)"
  type        = string
}

variable "gke_project_id" {
  description = "Project of the GKE cluster running Field Guide (its Workload Identity pool is <project>.svc.id.goog). Defaults to project_id"
  type        = string
  default     = ""
}

variable "k8s_namespace" {
  type    = string
  default = "field-guide"
}

variable "k8s_collector_sa" {
  description = "Kubernetes service account of the collector CronJob"
  type        = string
  default     = "field-guide"
}

variable "k8s_site_sa" {
  description = "Kubernetes service account of the site Deployment"
  type        = string
  default     = "field-guide-site"
}

variable "region" {
  type    = string
  default = "us-east1"
}

variable "org_id" {
  description = "Numeric GCP organization ID"
  type        = string
  default     = "123456789012"
}

variable "bucket_name" {
  type    = string
  default = "my-field-guide-site"
}
