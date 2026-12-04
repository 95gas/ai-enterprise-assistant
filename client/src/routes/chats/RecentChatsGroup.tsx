import { deleteChat, renameChat } from "@/api/chat"
import ConfirmDialog from "@/components/ui/custom/confirm-dialog"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import {
  SidebarGroup,
  SidebarGroupAction,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSkeleton,
} from "@/components/ui/sidebar"
import { Chat } from "@/lib/types/Chat"
import * as ContextMenu from "@radix-ui/react-context-menu"
import { Trans } from "@lingui/react/macro"
import { t } from "@lingui/core/macro"
import { Await, NavLink, useLocation, useNavigate } from "react-router-dom"
import { Edit2, MessagesSquare, Plus, Search, Trash2 } from "lucide-react"
import { FormEvent, Suspense, useEffect, useState } from "react"
import AsyncErrorAlert from "@/components/ui/custom/async-error-alert"
import { Alert } from "@/components/ui/alert"
import Repeat from "@/components/ui/custom/repeat"
import NewChatDialog from "./NewChatDialog"
import SearchChatsDialog from "./SearchChatsDialog"

function RecentChatsError({ open }: { open: boolean }) {
  return open
    ? <AsyncErrorAlert />
    : <Alert variant="destructive">.</Alert>
}

function RecentChatItem({
  chat,
  onDeleted,
  onRenamed,
}: {
  chat: Chat
  onDeleted: (chatId: string) => void
  onRenamed: (chatId: string, name: string) => void
}) {
  const [renameOpen, setRenameOpen] = useState(false)
  const [contextMenuOpen, setContextMenuOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [name, setName] = useState(chat.name ?? "")
  const [error, setError] = useState<string>()
  const [saving, setSaving] = useState(false)
  const location = useLocation()
  const navigate = useNavigate()
  const isCurrentChat = location.pathname === `/chats/${chat.id}`

  const submitRename = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const updatedName = name.trim()
    if (!updatedName) {
      setError(t`Chat name cannot be empty.`)
      return
    }

    setSaving(true)
    setError(undefined)
    try {
      const response = await renameChat(chat.id, updatedName)
      if (!response.ok) {
        setError(t`Failed to rename chat (${response.status}).`)
        return
      }

      setRenameOpen(false)
      onRenamed(chat.id, updatedName)
    } catch (renameError) {
      setError(renameError instanceof Error ? renameError.message : t`Failed to rename chat.`)
    } finally {
      setSaving(false)
    }
  }

  const removeChat = async () => {
    const response = await deleteChat(chat)
    if (response.ok) {
      onDeleted(chat.id)
      if (isCurrentChat) {
        navigate("/ask")
      }
    }
    return response
  }

  return (
    <>
      <ContextMenu.Root open={contextMenuOpen} onOpenChange={setContextMenuOpen}>
        <ContextMenu.Trigger asChild>
          <SidebarMenuItem>
            <NavLink to={"/chats/" + chat.id}>
              {({ isActive }) => (
                <SidebarMenuButton isActive={isActive} title={chat.name ?? t`New chat`}>
                  <MessagesSquare />
                  <span className="truncate">{chat.name ?? <Trans>New chat</Trans>}</span>
                </SidebarMenuButton>
              )}
            </NavLink>
          </SidebarMenuItem>
        </ContextMenu.Trigger>
        <ContextMenu.Portal>
          <ContextMenu.Content className="z-50 min-w-[8rem] overflow-hidden rounded-md border bg-popover p-1 text-popover-foreground shadow-md">
            <ContextMenu.Item
              className="relative flex cursor-default select-none items-center gap-2 rounded-sm px-2 py-1.5 text-sm outline-none focus:bg-accent focus:text-accent-foreground"
              onSelect={() => {
                setName(chat.name ?? "")
                setError(undefined)
                setContextMenuOpen(false)
                window.setTimeout(() => setRenameOpen(true), 0)
              }}
            >
              <Edit2 className="h-4 w-4" />
              <Trans>Rename</Trans>
            </ContextMenu.Item>
            <ContextMenu.Item
              className="relative flex cursor-default select-none items-center gap-2 rounded-sm px-2 py-1.5 text-sm text-destructive outline-none focus:bg-accent focus:text-accent-foreground"
              onSelect={() => setDeleteOpen(true)}
            >
              <Trash2 className="h-4 w-4" />
              <Trans>Delete</Trans>
            </ContextMenu.Item>
          </ContextMenu.Content>
        </ContextMenu.Portal>
      </ContextMenu.Root>

      <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
        <DialogContent>
          <form onSubmit={submitRename}>
            <DialogHeader>
              <DialogTitle><Trans>Rename chat</Trans></DialogTitle>
              <DialogDescription><Trans>Enter a new name for this chat.</Trans></DialogDescription>
            </DialogHeader>
            <Input
              className="my-4"
              value={name}
              onChange={(event) => setName(event.target.value)}
              aria-label={t`Chat name`}
              autoFocus
            />
            {error && <p className="mb-4 text-sm text-destructive" role="alert">{error}</p>}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setRenameOpen(false)}>
                <Trans>Cancel</Trans>
              </Button>
              <Button type="submit" disabled={saving}>
                {saving ? <Trans>Saving...</Trans> : <Trans>Save</Trans>}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        action="delete"
        objectName={chat.name ?? t`the conversation`}
        onSubmit={removeChat}
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        revalidateOnSuccess={false}
      />
    </>
  )
}

function ResolvedRecentChats({ chats }: { chats: Chat[] }) {
  const [visibleChats, setVisibleChats] = useState(chats)

  useEffect(() => {
    setVisibleChats(chats)
  }, [chats])

  const removeChat = (chatId: string) => {
    setVisibleChats((current) => current.filter((chat) => chat.id !== chatId))
  }
  const renameChat = (chatId: string, name: string) => {
    setVisibleChats((current) => current.map((chat) => chat.id === chatId ? { ...chat, name } : chat))
  }

  return visibleChats.slice(0, 5).map((chat) => (
    <RecentChatItem
      key={chat.id}
      chat={chat}
      onDeleted={removeChat}
      onRenamed={renameChat}
    />
  ))
}

function RecentChatsGroup({
  chats,
  open,
}: {
  chats: Chat[] | Promise<Chat[]>
  open: boolean
}) {
  const [searchOpen, setSearchOpen] = useState(false)

  return (
    <SidebarGroup>
      <SidebarGroupLabel><Trans>Recent chats</Trans></SidebarGroupLabel>
      <SidebarGroupAction
        className="right-10"
        aria-label={t`Search chats`}
        title={t`Search chats`}
        onClick={() => setSearchOpen(true)}
      >
        <Search />
      </SidebarGroupAction>
      <NewChatDialog>
        <SidebarGroupAction aria-label={t`New chat`} title={t`New chat`}>
          <Plus /> <span className="sr-only"><Trans>New chat</Trans></span>
        </SidebarGroupAction>
      </NewChatDialog>
      <SearchChatsDialog chats={chats} open={searchOpen} onOpenChange={setSearchOpen} />
      <SidebarGroupContent>
        <SidebarMenu>
          <Suspense fallback={<Repeat times={5}><SidebarMenuSkeleton showIcon /></Repeat>}>
            <Await resolve={chats} errorElement={<RecentChatsError open={open} />}>
              {(resolvedChats: Chat[]) => (
                <ResolvedRecentChats chats={resolvedChats} />
              )}
            </Await>
          </Suspense>
        </SidebarMenu>
      </SidebarGroupContent>
    </SidebarGroup>
  )
}

export default RecentChatsGroup
