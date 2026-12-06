import { z } from "zod"
import { useForm } from "react-hook-form"
import { zodResolver } from "@hookform/resolvers/zod"
import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from "../../ui/form"
import { Input } from "../../ui/input"
import { BasicError } from "@/components/ui/custom/error-alert"
import { t } from "@lingui/core/macro"
import { Trans } from "@lingui/react/macro"

function NewChatForm({ formId, setLoading, setError, onSuccess }: {
  formId: string,
  setLoading: (open: boolean) => void,
  setError: (error: BasicError | undefined) => void,
  onSuccess: (values: { name: string }) => void
}) {
  const formSchema = z.object({
    name: z.string().min(1, { message: t`Name required`})
  })

  const form = useForm<z.infer<typeof formSchema>>({
    resolver: zodResolver(formSchema),
    defaultValues: {
      name: ""
    }
  })

  async function onSubmit(chatName: z.infer<typeof formSchema>) {
    setLoading(true)
    setError(undefined)
    try {
      onSuccess(chatName)
      form.reset()
    } catch (error) {
      setError({ code: undefined, message: error instanceof Error ? error.message : t`Unable to start a new chat.` })
    } finally {
      setLoading(false)
    }

  }

  return (
    <Form {...form}>
      <form id={formId} onSubmit={form.handleSubmit(onSubmit)} className="grid gap-4">
        <FormField
          control={form.control}
          name="name"
          render={({ field }) => (
            <FormItem>
              <FormLabel><Trans>Chat name</Trans></FormLabel>
              <FormControl>
                <Input className="bg-card ring-offset-card" placeholder={t`Chat name`} {...field} />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
      </form>
    </Form>
  )
}

export default NewChatForm
