// Chat screen parts (task 6.1, DESIGN §17.2), shared by the web app and the widget
// (task 7.1).
export {
  type Assistant,
  type CitationPreview,
  type Consent,
  type ConsentChoice,
  type Conversation,
  type ConversationDetail,
  type HandoverAnswer,
  type HandoverInfo,
  type PageContext,
  type SourceActionCard,
  type SourceActionResponse,
  type SourceAudienceDirectory,
  createConversation,
  deleteConversation,
  getAssistant,
  getCitation,
  getConsent,
  getConversation,
  listConversations,
  renameConversation,
  saveConsent,
} from "./client";
export {
  CONSENT_CATEGORIES,
  ConsentCard,
  ConsentPrompt,
  ConsentSwitches,
} from "./consent";
export { citationNumber, markCitations } from "./cite";
export {
  HandoverBar,
  LeaveMessageForm,
  nobodyText,
  waitText,
} from "./handover";
export {
  AnswerText,
  ConfirmToolCard,
  FeedbackDialog,
  LowConfidenceHint,
  MessageView,
  OfferHumanCard,
  fileSize,
} from "./messages";
export {
  CitationChip,
  SourceIcon,
  SourcePanel,
  useCitationPreview,
} from "./sources";
export { SseParser, type SseEvent, readStream } from "./sse";
export {
  type ChatMessage,
  type ChatState,
  type Citation,
  type Desk,
  type Handover,
  type MessageFile,
  chatReducer,
  emptyChat,
  fromLive,
  fromSaved,
} from "./state";
export { ChatThread, type ChatThreadProps } from "./thread";
export { type ChatController, type ChatOptions, useChat } from "./useChat";
