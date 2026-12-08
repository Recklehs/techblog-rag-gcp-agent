terraform {
  required_version = ">= 1.15"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }
  # 상태 파일은 로컬(.gitignore). 팀으로 쓰면 GCS backend 로 옮긴다.
}

provider "google" {
  project = var.project_id
  region  = var.region
  # billingbudgets API 는 사용자 ADC 일 때 쿼터 프로젝트 헤더가 있어야 한다
  user_project_override = true
  billing_project       = var.project_id
}
