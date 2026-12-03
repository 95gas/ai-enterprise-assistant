import { AssistantMessage, UserMessage } from "@/lib/types/Message";
import { PropsWithChildren } from "react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "../ui/dialog";
import { Trans } from "@lingui/react/macro";
import { ScrollArea, ScrollBar } from "../ui/scroll-area";

function MessageInfoDialog({ userMessage, assistantMessage, children }: PropsWithChildren & { userMessage: UserMessage, assistantMessage: AssistantMessage }) {
  return (
    <Dialog>
      <DialogTrigger asChild>
        {children}
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle><Trans>Message information</Trans></DialogTitle>
          <DialogDescription><Trans>Information of the selected message</Trans></DialogDescription>
        </DialogHeader>
        <ScrollArea>
          <div className="space-y-2 max-h-96">
            <div><Trans>Question: {userMessage.content}</Trans></div>
            <div><Trans>Used tokens: {assistantMessage.metadata.input_tokens} (input), {assistantMessage.metadata.output_tokens} (output)</Trans></div>
            <div><Trans>LLM model: {assistantMessage.metadata.llm_model}</Trans></div>
          </div>
          <ScrollBar orientation="vertical" />
        </ScrollArea>
      </DialogContent>
    </Dialog>
  )
}

export default MessageInfoDialog