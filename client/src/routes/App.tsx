import { Outlet, useLocation, useNavigate } from "react-router-dom"
import ProtectedRoute from "@/components/providers/ProtectedRoute"
import { Route } from "@/lib/types/Route"
import ChatsRoute from "./chats/ChatsPage"
import NotFoundPage from "./NotFoundPage"
import { useEffect } from "react"
import { Toaster } from "@/components/ui/sonner"
import DocumentRoute from "./documents/DocumentPage"
import AskRoute from "./ask/AskPage"
import AppSidebar from "./AppSidebar"
import ManualRoute from "./pages/ManualPage"
import PrivacyRoute from "./pages/PrivacyPage"
import SettingsRoute from "./settings/SettingsPage"
import { UploadDocumentsProvider } from "./documents/UploadDocumentsCard"
import { ChatActivityProvider } from "@/components/providers/ChatActivityProvider"


function App() {
  const location = useLocation()
  const navigate = useNavigate()

  useEffect(() => {
    if (location.pathname === "/") {
      navigate('/ask', { replace: true })
    }
  }, [navigate, location.pathname])

  return (
    <UploadDocumentsProvider>
      <ChatActivityProvider>
        <AppSidebar/>
        <div className="w-full">
          <Outlet />
          <Toaster />
        </div>
      </ChatActivityProvider>
    </UploadDocumentsProvider>
  )
}

const AppRoute: Route = {
  path: "",
  element: (
    <ProtectedRoute>
      <App/>
    </ProtectedRoute>
  ),
  errorElement: <NotFoundPage/>,
  children: [
    AskRoute,
    ChatsRoute,
    DocumentRoute,
    SettingsRoute,
    ManualRoute,
    PrivacyRoute
  ]
}

export default AppRoute
