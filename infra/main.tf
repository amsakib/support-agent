# The server: one Lightsail machine with a fixed address and a firewall.
#
#   terraform -chdir=infra init
#   terraform -chdir=infra plan
#   terraform -chdir=infra apply      costs USD 12 a month until `destroy`
#
# The state file stays on this laptop. Git ignores it.

terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region  = "ap-southeast-1" # Singapore. Mumbai includes only half the traffic
  profile = "support-agent"  # made with `aws configure --profile support-agent`
}

variable "ssh_public_key" {
  # Lightsail accepts only RSA here:
  #   ssh-keygen -t rsa -b 4096 -f ~/.ssh/support-agent
  description = "Path of the public key. The private one never leaves the laptop"
  type        = string
  default     = "~/.ssh/support-agent.pub"
}

# Lightsail wants every name to be unique, also between different kinds of things: a
# server and its address cannot both be called "support-agent"
resource "aws_lightsail_key_pair" "deploy" {
  name       = "support-agent-deploy"
  public_key = file(pathexpand(var.ssh_public_key))
}

resource "aws_lightsail_instance" "server" {
  name              = "support-agent-server"
  availability_zone = "ap-southeast-1a"
  blueprint_id      = "ubuntu_24_04"
  bundle_id         = "small_3_0" # 2 GB memory, 2 vCPU, 60 GB disk, USD 12 a month
  ip_address_type   = "ipv4"      # one address means one firewall to get right
  key_pair_name     = aws_lightsail_key_pair.deploy.name

  # Runs once, as root, when the machine starts for the first time. A change here
  # would replace the machine and its data, so later changes are made by hand
  user_data = <<-SCRIPT
    #!/bin/bash
    set -eu
    apt-get update
    apt-get install -y docker.io docker-compose-v2
    usermod -aG docker ubuntu
    # Room for a short peak, so that Linux does not kill Postgres
    fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile
    echo '/swapfile none swap sw 0 0' >> /etc/fstab && swapon -a
    touch /var/lib/support-agent-ready
  SCRIPT

  lifecycle {
    ignore_changes = [user_data]
  }
}

resource "aws_lightsail_static_ip" "address" {
  name = "support-agent"
}

resource "aws_lightsail_static_ip_attachment" "address" {
  static_ip_name = aws_lightsail_static_ip.address.name
  instance_name  = aws_lightsail_instance.server.name
}

# Replaces all of Lightsail's own rules. What is not listed here is closed, so
# Postgres, the API and the payment provider cannot be reached from outside
resource "aws_lightsail_instance_public_ports" "firewall" {
  instance_name = aws_lightsail_instance.server.name

  dynamic "port_info" {
    for_each = {
      22  = "deploy, only with the key"
      80  = "Caddy: certificates, and sending browsers to HTTPS"
      443 = "Caddy"
    }
    content {
      protocol  = "tcp"
      from_port = port_info.key
      to_port   = port_info.key
      cidrs     = ["0.0.0.0/0"]
    }
  }
}

output "address" {
  description = "The value of the A record"
  value       = aws_lightsail_static_ip.address.ip_address
}
