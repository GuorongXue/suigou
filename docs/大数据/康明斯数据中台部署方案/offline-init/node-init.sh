#!/usr/bin/env bash
# 单节点初始化（幂等，可重复执行）。用法：sudo bash node-init.sh
# 前置：/tmp/hosts.append /tmp/jdk21.tar.gz 已由 run-all.sh 分发
set -euo pipefail
REPO_IP=192.168.248.47

[[ $EUID -eq 0 ]] || { echo "请用 sudo 执行"; exit 1; }

## 1. yum 仓库指向仓库机
mkdir -p /etc/yum.repos.d/disabled
mv /etc/yum.repos.d/rocky*.repo /etc/yum.repos.d/disabled/ 2>/dev/null || true
cat > /etc/yum.repos.d/offline.repo <<EOF
[offline]
name=offline
baseurl=http://${REPO_IP}/offline/rpms
enabled=1
gpgcheck=0
EOF
dnf clean all

## 2. 基础工具包
dnf install -y vim zip unzip tar wget curl rsync lrzsz \
  net-tools telnet nmap-ncat lsof psmisc tree jq \
  htop sysstat iotop tmux bash-completion dos2unix chrony \
  libicu gdisk parted xfsprogs bind-utils tcpdump ethtool \
  smartmontools policycoreutils-python-utils dnf-plugins-core xz bzip2

## 3. /etc/hosts（标记段，幂等）
sed -i '/# BIGDATA-BEGIN/,/# BIGDATA-END/d' /etc/hosts
{ echo "# BIGDATA-BEGIN"; cat /tmp/hosts.append; echo "# BIGDATA-END"; } >> /etc/hosts

## 4. 时钟：指向仓库机
cat > /etc/chrony.conf <<EOF
server ${REPO_IP} iburst
driftfile /var/lib/chrony/drift
makestep 1.0 3
EOF
timedatectl set-timezone Asia/Shanghai
systemctl enable --now chronyd
systemctl restart chronyd
chronyc makestep || true

## 5. OS 基线（清单 §2.2；SELinux/防火墙为验证环境从宽，生产按甲方基线收紧）
sed -i 's/^SELINUX=enforcing/SELINUX=permissive/' /etc/selinux/config
setenforce 0 || true
systemctl disable --now firewalld 2>/dev/null || true

cat > /etc/systemd/system/disable-thp.service <<'EOF'
[Unit]
Description=Disable Transparent Huge Pages
After=sysinit.target
[Service]
Type=oneshot
ExecStart=/bin/sh -c 'echo never > /sys/kernel/mm/transparent_hugepage/enabled; echo never > /sys/kernel/mm/transparent_hugepage/defrag'
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload && systemctl enable --now disable-thp

swapoff -a
sed -i 's|^\([^#].*\bswap\b.*\)|#\1|' /etc/fstab

cat > /etc/security/limits.d/99-bigdata.conf <<'EOF'
* soft nofile 65536
* hard nofile 65536
* soft nproc  65536
* hard nproc  65536
EOF

cat > /etc/sysctl.d/99-bigdata.conf <<'EOF'
vm.swappiness = 1
vm.max_map_count = 262144
net.core.somaxconn = 4096
EOF
sysctl --system > /dev/null

## 6. JDK 21
if [[ -f /tmp/jdk21.tar.gz ]]; then
  mkdir -p /opt/java
  tar xzf /tmp/jdk21.tar.gz -C /opt/java
  JDK_DIR=$(ls -d /opt/java/jdk-21* 2>/dev/null | head -1)
  [[ -n $JDK_DIR ]] && ln -sfn "$JDK_DIR" /opt/java/default
  cat > /etc/profile.d/java.sh <<'EOF'
export JAVA_HOME=/opt/java/default
export PATH=$JAVA_HOME/bin:$PATH
EOF
fi

echo "== $(hostname) init done =="
