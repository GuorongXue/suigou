#!/usr/bin/env bash
# Oracle Linux 9.x 虚拟机信息核验脚本
# 用法: bash check-vm-info.sh   (建议 root 或 sudo 运行，部分项普通用户拿不全)

LINE="============================================================"

section() { echo; echo "$LINE"; echo "## $1"; echo "$LINE"; }

section "1. 操作系统与内核"
cat /etc/os-release | grep -E '^(NAME|VERSION)='
echo "内核版本 : $(uname -r)"
echo "架构     : $(uname -m)"
echo "主机名   : $(hostname)"
echo "运行时长 : $(uptime -p 2>/dev/null || uptime)"

section "2. 虚拟化平台"
if command -v systemd-detect-virt &>/dev/null; then
  echo "虚拟化类型 : $(systemd-detect-virt)"
fi
command -v dmidecode &>/dev/null && {
  echo "厂商       : $(dmidecode -s system-manufacturer 2>/dev/null)"
  echo "产品       : $(dmidecode -s system-product-name 2>/dev/null)"
}

section "3. CPU"
lscpu | grep -E '^(Model name|型号名称|CPU\(s\)|Socket|每个座|Core|每个核|Thread|NUMA node\(s\)|CPU MHz)' 
echo
echo "负载(1/5/15min): $(cut -d' ' -f1-3 /proc/loadavg)"

section "4. 内存"
free -h
echo
echo "--- 内存条明细(需root) ---"
dmidecode -t memory 2>/dev/null | grep -E '^\s+(Size|Speed|Type):' | grep -v 'No Module' | sort | uniq -c

section "5. Swap"
swapon --show 2>/dev/null || echo "未启用 swap"

section "6. 磁盘与分区"
echo "--- 块设备 ---"
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT
echo
echo "--- 文件系统使用率 ---"
df -hT -x tmpfs -x devtmpfs -x overlay
echo
echo "--- LVM(如有) ---"
command -v vgs &>/dev/null && { vgs 2>/dev/null; lvs 2>/dev/null; }

section "7. 磁盘使用率告警(>80%)"
df -h -x tmpfs -x devtmpfs --output=pcent,target | awk 'NR>1 {gsub(/%/,"",$1); if ($1+0 > 80) print "  [警告] " $2 " 使用率 " $1 "%"}'
echo "(无输出即全部低于80%)"

section "8. 网络"
ip -br addr show
echo
echo "默认路由 : $(ip route show default 2>/dev/null)"
echo "DNS      : $(grep ^nameserver /etc/resolv.conf | awk '{print $2}' | tr '\n' ' ')"

section "9. 时间与时区"
timedatectl 2>/dev/null | grep -E 'Local time|Time zone|synchronized'

section "10. SELinux 与防火墙"
echo "SELinux  : $(getenforce 2>/dev/null || echo 未知)"
systemctl is-active firewalld &>/dev/null && echo "firewalld: active" || echo "firewalld: inactive"

section "汇总"
CPUS=$(nproc)
MEM=$(free -g | awk '/^Mem/{print $2}')
DISK=$(lsblk -b -d -o SIZE,TYPE 2>/dev/null | awk '$2=="disk"{s+=$1} END{printf "%.0f", s/1024/1024/1024}')
echo "CPU ${CPUS} 核 | 内存 ${MEM} GiB | 磁盘合计 ${DISK} GiB"
echo "核验完成: $(date '+%F %T')"
