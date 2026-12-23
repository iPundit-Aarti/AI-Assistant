// The portal's sections (DESIGN §17.3). Navigation shows only sections that exist: each
// task that builds a section's pages switches `available` on.
import {
  Bot,
  FileText,
  Gauge,
  Globe,
  History,
  House,
  type LucideIcon,
  MessageSquareShare,
  PanelsTopLeft,
  Plug,
  Settings,
  ShieldCheck,
  Users,
  Wrench,
} from "lucide-react";

export interface Section {
  label: string;
  to: string;
  icon: LucideIcon;
  available: boolean;
}

export const SECTIONS: Section[] = [
  { label: "Home", to: "/portal", icon: House, available: true },
  { label: "Sources", to: "/portal/sources", icon: Plug, available: true }, // task 2.5
  {
    label: "Documents",
    to: "/portal/documents",
    icon: FileText,
    available: true,
  }, // task 2.6
  {
    label: "Review",
    to: "/portal/review",
    icon: ShieldCheck,
    available: true,
  }, // task 2.6
  {
    label: "People & roles",
    to: "/portal/people",
    icon: Users,
    available: true,
  }, // task 4.4
  {
    label: "Personal data sets",
    to: "/portal/datasets",
    icon: PanelsTopLeft,
    available: true,
  }, // task 4.5
  { label: "AI models", to: "/portal/models", icon: Bot, available: true }, // task 6.2
  {
    label: "Web search",
    to: "/portal/web-search",
    icon: Globe,
    available: true,
  }, // pilot part C1
  { label: "Tools", to: "/portal/tools", icon: Wrench, available: true }, // task 8.3
  {
    label: "Widget",
    to: "/portal/widget",
    icon: PanelsTopLeft,
    available: true,
  }, // task 7.3
  {
    label: "Handover",
    to: "/portal/handover",
    icon: MessageSquareShare,
    available: true,
  }, // task 10.4
  { label: "Quality", to: "/portal/quality", icon: Gauge, available: false },
  { label: "Audit", to: "/portal/audit", icon: History, available: true }, // task 6.2
  {
    label: "Settings",
    to: "/portal/settings",
    icon: Settings,
    available: true,
  }, // task 2.7
];

export const availableSections = (): Section[] =>
  SECTIONS.filter((section) => section.available);
