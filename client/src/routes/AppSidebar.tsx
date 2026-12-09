import { Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupContent, SidebarGroupLabel, SidebarHeader, SidebarMenu, SidebarMenuBadge, SidebarMenuButton, SidebarMenuItem, useSidebar } from "@/components/ui/sidebar"
import { Route } from "@/lib/types/Route"
import { ReactNode, useEffect, useMemo, useState } from "react"
import AppRoute from "./App"
import { Link, NavLink, useLocation, useNavigate, useRevalidator } from "react-router-dom"
import { AppSummary, getVisibleApps } from "@/api/apps"
import { getChats, newChat } from "@/api/chat"
import { Chat } from "@/lib/types/Chat"
import { BookOpen, LayoutGrid, LoaderCircle, Settings, ShieldUser } from "lucide-react"
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar"
import useAuth from "@/lib/hooks/useAuth"
import { ChevronsUpDown, Fuel, Languages, Laptop, LogOut, Moon, Sun, SunMoon, User } from "lucide-react"
import { DropdownMenu } from "@radix-ui/react-dropdown-menu"
import { DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuPortal, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import UserProfileDialog from "@/components/sections/UserProfileDialog"
import ConfirmDialog from "@/components/ui/custom/confirm-dialog"
import { useTheme } from "@/lib/hooks/useTheme"
import { Select, Trans } from "@lingui/react/macro"
import { t } from "@lingui/core/macro"
import { dynamicActivate } from "@/i18n"
import TokenUsageDialog from "@/components/sections/TokenUsageDialog"
import RecentChatsGroup from "./chats/RecentChatsGroup"
import { useDocumentsUploading } from "./documents/UploadDocumentsContext"
import { toast } from "sonner"
import { subscribeToChatNameUpdates } from "@/lib/events/chat"

function getRouteLiks(routes: Route[]): {
  path: string,
  name: ReactNode,
  sidebar: {
    group: string,
    icon: ReactNode
  }
}[] {
  const routesWithLinks = routes.filter(route => route.handle?.getPageSidebar !== undefined && route.path !== undefined)
  const links = routesWithLinks.map(route => ({
    path: route.path!,
    name: route.handle!.getPageName(undefined),
    sidebar: route.handle!.getPageSidebar!(undefined)
  }))
  const childrenLinks = routes.map(route => route.children ? getRouteLiks(route.children) : []).flat(1)

  return [...links, ...childrenLinks]
}

function AppSidebar() {
  const { user, logout } = useAuth()
  const documentsUploading = useDocumentsUploading()
  const { setTheme } = useTheme()

  const revalidator = useRevalidator()
  const navigate = useNavigate()
  const location = useLocation()
  const { isMobile } = useSidebar()

  const [logoutOpen, setLogoutOpen] = useState(false)
  const [profileOpen, setProfileOpen] = useState(false)
  const [usageOpen, setUsageOpen] = useState(false)
  const [recentChats, setRecentChats] = useState<Chat[] | Promise<Chat[]>>([])
  const [creatingChat, setCreatingChat] = useState(false)

  const createNewChat = async () => {
    if (creatingChat) return
    setCreatingChat(true)
    try {
      const response = await newChat("New chat")
      if (!response.ok) {
        throw new Error(t`Unable to start a new chat.`)
      }

      const chat = await response.json() as Chat
      const chatWithEditDate = {
        ...chat,
        last_edit: new Date().toISOString().replace(/-/g, "/").replace("T", " ").slice(0, 19),
      }
      setRecentChats((current) => Promise.resolve(current).then((loadedChats) => [
        chatWithEditDate,
        ...loadedChats.filter((existingChat) => existingChat.id !== chat.id),
      ]))
      navigate(`/chats/${chat.id}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : t`Unable to start a new chat.`)
    } finally {
      setCreatingChat(false)
    }
  }

  const removeRecentChat = (chatId: string) => {
    setRecentChats((current) =>
      Promise.resolve(current).then((chats) => chats.filter((chat) => chat.id !== chatId)),
    )
  }

  useEffect(() => {
    if (revalidator.state === "idle") {
      setRecentChats(getChats())
    }
  }, [revalidator.state])

  useEffect(() => subscribeToChatNameUpdates(({ chatId, name }) => {
    const last_edit = new Date().toISOString().replace(/-/g, "/").replace("T", " ").slice(0, 19)
    setRecentChats((current) => Promise.resolve(current).then((chats) => chats.map((chat) =>
      chat.id === chatId ? { ...chat, name, last_edit } : chat,
    )))
  }), [])

  // The /apps endpoint is gated by visibility_groups + app_specific.
  // Empty list = no Apps section.
  const [apps, setApps] = useState<AppSummary[]>([])
  useEffect(() => {
    let cancelled = false
    getVisibleApps().then((list) => {
      if (!cancelled) setApps(list)
    })
    return () => {
      cancelled = true
    }
  }, [])
  
  const links = useMemo(() => {
    const routeLinks = getRouteLiks([AppRoute])
    const groupedLinks = new Map<string, typeof routeLinks>()
    for (const link of routeLinks) {
      const group = groupedLinks.get(link.sidebar.group)
      if (group) {
        group.push(link)
      } else {
        groupedLinks.set(link.sidebar.group, [link])
      }

    }

    return groupedLinks
  }, [])

  return(
    <Sidebar className="border-r border-sidebar-border">
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <Link to="/">
              <SidebarMenuButton size={"lg"}>
                <img src={"/logo.svg"} alt={import.meta.env.VITE_NAME} className="h-6 w-auto dark:brightness-0 dark:invert"/>
              </SidebarMenuButton>
            </Link>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        {[...links.keys()].map(key => (
          <SidebarGroup key={"navgroup" + key}>
            <SidebarGroupLabel>
              <Select
                value={key}
                _workarea={"Work Area"}
                _information={"Information"}
                other={"Unknown"}
              />
            </SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                {links.get(key)?.map((route, index) => (
                  <SidebarMenuItem key={"nav" + index}>
                    {route.path === "ask" ? (
                      <SidebarMenuButton
                        isActive={location.pathname === "/ask"}
                        className="data-[active=true]:bg-zinc-200/80 data-[active=true]:font-medium data-[active=true]:text-zinc-900 dark:data-[active=true]:bg-zinc-800 dark:data-[active=true]:text-zinc-100"
                        onClick={() => void createNewChat()}
                        disabled={creatingChat}
                      >
                        {route.sidebar.icon} <span>{route.name}</span>
                      </SidebarMenuButton>
                    ) : (
                      <NavLink to={route.path}>
                        {({ isActive }) => (
                          <SidebarMenuButton
                            isActive={isActive}
                            className="data-[active=true]:bg-zinc-200/80 data-[active=true]:font-medium data-[active=true]:text-zinc-900 dark:data-[active=true]:bg-zinc-800 dark:data-[active=true]:text-zinc-100"
                          >
                            {route.sidebar.icon} <span>{route.name}</span>
                            {route.path === "documents" && documentsUploading && (
                              <SidebarMenuBadge className="static ml-auto h-5 w-auto shrink-0 gap-1 rounded-full bg-primary/10 px-2 text-primary">
                                <LoaderCircle className="size-3 animate-spin" aria-hidden="true" />
                                <Trans>Processing</Trans>
                              </SidebarMenuBadge>
                            )}
                          </SidebarMenuButton>
                        )}
                      </NavLink>
                    )}
                  </SidebarMenuItem>
                ))}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        ))}
        {/* Apps tiles open a standard chat session. */}
        {apps.length > 0 && (
          <SidebarGroup key="apps">
            <SidebarGroupLabel>
              <Trans>Apps</Trans>
            </SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                {apps.map((app) => (
                  <SidebarMenuItem key={"app-" + app.id}>
                    <SidebarMenuButton
                      onClick={() => navigate("/ask")}
                      title={app.description}
                    >
                      <LayoutGrid className="size-4" />
                      <span>{app.name}</span>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                ))}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        )}
        <RecentChatsGroup chats={recentChats} open onDeleted={removeRecentChat} />
      </SidebarContent>
      <SidebarFooter>
        <SidebarMenu>
          <SidebarMenuItem>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <SidebarMenuButton size={"lg"}>
                  <Avatar>
                    <AvatarImage src="" alt="@you" />
                    <AvatarFallback>
                      <User className="h-5 w-5"/>
                    </AvatarFallback>
                  </Avatar>
                  <div className="grid flex-1 text-left text-sm leading-tight">
                    <span className="truncate font-semibold">{user?.name}</span>
                    <span className="truncate text-xs">{user?.email}</span>
                  </div>
                  <ChevronsUpDown className="ml-auto size-4" />
                </SidebarMenuButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                className="w-[--radix-dropdown-menu-trigger-width] min-w-56 rounded-lg"
                side={isMobile ? "top" : "right"}
                align="end"
                sideOffset={4}
              >
                <DropdownMenuLabel>
                  <Trans>User settings</Trans>
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuSub>
                  <DropdownMenuSubTrigger>
                    <SunMoon className="h-4 w-4 mr-2"/>
                    <Trans>Theme</Trans>
                  </DropdownMenuSubTrigger>
                  <DropdownMenuPortal>
                    <DropdownMenuSubContent>
                      <DropdownMenuItem onClick={() => setTheme('system')}>
                        <Laptop className="h-4 w-4 mr-2"/>
                        <Trans>System theme</Trans>
                      </DropdownMenuItem>
                      <DropdownMenuItem onClick={() => setTheme('light')}>
                        <Sun className="h-4 w-4 mr-2"/>
                        <Trans>Light theme</Trans>
                      </DropdownMenuItem>
                      <DropdownMenuItem onClick={() => setTheme('dark')}>
                        <Moon className="h-4 w-4 mr-2"/>
                        <Trans>Dark theme</Trans>
                      </DropdownMenuItem>
                    </DropdownMenuSubContent>
                  </DropdownMenuPortal>
                </DropdownMenuSub>
                <DropdownMenuSub>
                  <DropdownMenuSubTrigger>
                    <Languages className="h-4 w-4 mr-2"/>
                    <Trans>Language</Trans>
                  </DropdownMenuSubTrigger>
                  <DropdownMenuPortal>
                    <DropdownMenuSubContent>
                      <DropdownMenuItem onClick={() => dynamicActivate('it')}>
                        Italiano
                      </DropdownMenuItem>
                      <DropdownMenuItem onClick={() => dynamicActivate('en')}>
                        English
                      </DropdownMenuItem>
                      <DropdownMenuItem onClick={() => dynamicActivate('zh')}>
                        中文
                      </DropdownMenuItem>
                    </DropdownMenuSubContent>
                  </DropdownMenuPortal>
                </DropdownMenuSub>
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={() => navigate("/settings")}>
                  <Settings className="mr-2 h-4 w-4" />
                  <Trans>Settings</Trans>
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => navigate("/manual")}>
                  <BookOpen className="mr-2 h-4 w-4" />
                  <Trans>Manual</Trans>
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => navigate("/privacy")}>
                  <ShieldUser className="mr-2 h-4 w-4" />
                  <Trans>Privacy Policy</Trans>
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <UserProfileDialog open={profileOpen} onOpenChange={setProfileOpen}>
                  <DropdownMenuItem onClick={(e) => { setProfileOpen(!profileOpen); e.preventDefault() }}>
                    <User className="mr-2 h-4 w-4" />
                    <span><Trans>User Data</Trans></span>
                  </DropdownMenuItem>
                </UserProfileDialog>
                <TokenUsageDialog open={usageOpen} onOpenChange={setUsageOpen}>
                  <DropdownMenuItem onClick={(e) => { setUsageOpen(!usageOpen); e.preventDefault() }}>
                    <Fuel className="mr-2 h-4 w-4" />
                    <span><Trans>Tokens Consumption</Trans></span>
                  </DropdownMenuItem>
                </TokenUsageDialog>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => setLogoutOpen(true)}>
                  <LogOut className="mr-2 h-4 w-4" />
                  <span><Trans>Logout</Trans></span>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <ConfirmDialog action={"logout"} objectName={user?.name ?? t`user`} onSubmit={logout} open={logoutOpen} onOpenChange={setLogoutOpen} />
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarFooter>
    </Sidebar>
  )
}

export default AppSidebar
