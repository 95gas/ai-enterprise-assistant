import { useLocation, useNavigate } from "react-router-dom"
import useAuth from "@/lib/hooks/useAuth"
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import { z } from "zod"
import { useForm } from "react-hook-form"
import { zodResolver } from "@hookform/resolvers/zod"
import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from "@/components/ui/form"
import { Input } from "../../components/ui/input"
import { useEffect, useState } from "react"
import LoadingButton from "@/components/ui/custom/loading-button"
import ErrorAlert, { BasicError } from "@/components/ui/custom/error-alert"
import { Trans } from "@lingui/react/macro";

const formSchema = z.object({
  email: z.string().min(1, { message: `E-mail required` }).email({ message: `Invalid e-mail address` }),
  password: z.string().min(1, { message: `Password required` })
})

function LoginPage() {
  const { user, login } = useAuth()
  const navigate = useNavigate()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<BasicError>()

  const location = useLocation()
  const from = location.state?.from as string || '/'

  useEffect(() => {
    if (user) {
      navigate(from, { replace: true })
    }
  }, [from, navigate, user])

  const form = useForm<z.infer<typeof formSchema>>({
    resolver: zodResolver(formSchema),
    defaultValues: {
      email: "",
      password: ""
    },
  })
  
  async function onSubmit(values: z.infer<typeof formSchema>) {
    setLoading(true)
    const res = await login(values.email, values.password)
    setLoading(false)

    if (!res.ok) {
      const body = await res.json()
      setError({code: res.status, message: body.message})
    } else {
      navigate(from, { replace: true })
    }
  }

  return (
    <main className="relative flex min-h-screen w-full items-center justify-center overflow-hidden bg-background px-4 py-10">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top,hsl(var(--primary)/0.12),transparent_58%)]"
      />
      <Card className="relative w-full max-w-md rounded-2xl border-border/70 bg-card/95 shadow-xl shadow-black/10 backdrop-blur">
        <CardHeader className="space-y-5 pb-5">
          <img src="/logo.svg" alt="AskMe" className="h-8 w-auto dark:brightness-0 dark:invert" />
          <div className="space-y-2">
            <CardTitle className="text-2xl font-semibold tracking-tight">
              <Trans>Welcome back</Trans>
            </CardTitle>
            <CardDescription>
              <Trans>Sign in to continue to your workspace.</Trans>
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <Form {...form}>
            <form id="login" onSubmit={form.handleSubmit(onSubmit)} className="grid gap-5">
              <FormField
                control={form.control}
                name="email"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel><Trans>E-mail</Trans></FormLabel>
                    <FormControl>
                      <Input
                        type="email"
                        autoComplete="username"
                        placeholder="email@example.com"
                        className="h-11 rounded-lg bg-background/80 ring-offset-card"
                        {...field}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="password"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel><Trans>Password</Trans></FormLabel>
                    <FormControl>
                      <Input
                        type="password"
                        autoComplete="current-password"
                        placeholder="Password"
                        className="h-11 rounded-lg bg-background/80 ring-offset-card"
                        {...field}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </form>
          </Form>
          <ErrorAlert className="mt-4" error={error} />
        </CardContent>
        <CardFooter className="pt-2">
          <LoadingButton
            loading={loading}
            className="h-11 w-full rounded-lg font-medium shadow-sm"
            form="login"
            type="submit"
          >
            <Trans>Sign in</Trans>
          </LoadingButton>
        </CardFooter>
      </Card>
    </main>
  )
}

export default LoginPage
