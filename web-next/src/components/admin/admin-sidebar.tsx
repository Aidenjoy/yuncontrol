"use client"

import {
  Activity,
  Cable,
  FolderDown,
  Gauge,
  Info,
  KeyRound,
  Laptop,
  LineChart,
  Mail,
  Megaphone,
  Package,
  SlidersHorizontal,
  UserCog,
  Users,
} from "lucide-react"
import { useTranslations } from "next-intl"

import { WorkspaceSectionSidebar } from "@/components/workspace-section-sidebar"
import { useWorkspace } from "@/components/workspace-context"
import {
  adminNavigation,
  isAdminServiceSection,
  servicePageKey,
  type AdminSection,
} from "@/features/admin/navigation"

const ICONS = {
  overview: LineChart,
  users: Users,
  usage: Gauge,
  devices: Laptop,
  connections: Cable,
  quality: Activity,
  team: UserCog,
  announcements: Megaphone,
  plugins: Package,
  resources: Package,
  releases: FolderDown,
  "service-general": SlidersHorizontal,
  "service-auth": KeyRound,
  "service-email": Mail,
  "service-info": Info,
} satisfies Record<AdminSection, typeof LineChart>

export function AdminSidebar({ contained = false }: { contained?: boolean }) {
  const t = useTranslations("admin")
  const tTabs = useTranslations("pages.opsDashboard.tabs")
  const tTeam = useTranslations("pages.team")
  const tService = useTranslations("pages.service")
  const tAnnouncement = useTranslations("announcement.admin")
  const { adminSection, navigate } = useWorkspace()

  const label = (section: AdminSection): string => {
    if (section === "connections") return t("connections.title")
    if (section === "plugins") return "插件管理"
    if (section === "resources") return "专家·技能·连接器"
    if (section === "releases") return t("releases.title")
    if (section === "team") return tTeam("title")
    if (section === "announcements") return tAnnouncement("title")
    if (isAdminServiceSection(section)) return tService(`sections.${servicePageKey(section)}.title`)
    return tTabs(section)
  }

  return (
    <WorkspaceSectionSidebar<AdminSection>
      contained={contained}
      title={t("title")}
      activeId={adminSection}
      onNavigate={(section) => navigate("admin", section)}
      groups={adminNavigation.map(({ group, sections }) => ({
        id: group,
        label: t(`groups.${group}`),
        items: sections.map((section) => ({ id: section, label: label(section), icon: ICONS[section] })),
      }))}
    />
  )
}
