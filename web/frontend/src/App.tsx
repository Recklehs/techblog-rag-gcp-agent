import { useCallback, useEffect, useRef, useState, type ReactNode } from "react"
import {
  ArrowUp, BookOpenText, ChevronDown, CircleAlert, CircleCheck, CircleHelp, ExternalLink,
  FileSearch, LogOut, PenLine, ShieldCheck,
} from "lucide-react"

import { InteractiveHoverButton } from "@/components/block/interactive-hover-button"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"

// ---- web.py API 계약 (바꾸지 않는다) ----
type Verdict = "supported" | "unverified" | "insufficient" | "link_not_in_results"
type Sentence = { text: string; verdict: Verdict; reason?: string; kept: boolean }
type Source = { url: string; title?: string; company?: string; lang?: string }
type Result = { answer?: string; sentences?: Sentence[]; sources?: Source[]; verified?: boolean; remaining?: number }
type Sample = Result & { question: string }
type Turn = { id: number; question: string; result?: Result; error?: string }

declare global {
  interface Window { google?: any }
}

const MAX_QUESTION = 500
const CLIENT_ID = (() => {
  const v = document.querySelector<HTMLMetaElement>('meta[name="google-client-id"]')?.content ?? ""
  return v.startsWith("__") ? "" : v
})()

class ApiError extends Error {
  constructor(message: string, public status: number) { super(message) }
}

async function api<T>(path: string, token: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { Authorization: "Bearer " + token, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new ApiError(typeof data.detail === "string" ? data.detail : `요청이 실패했습니다 (${r.status})`, r.status)
  return data as T
}

// ---- 문장 표시 ----
const VERDICT: Record<Verdict, { label: string; cls: string; Icon: typeof CircleCheck }> = {
  supported: { label: "근거 확인됨", cls: "border-ok/25 bg-ok/10 text-ok", Icon: CircleCheck },
  unverified: { label: "검증 안 됨", cls: "border-warn/25 bg-warn/10 text-warn", Icon: CircleHelp },
  insufficient: { label: "근거 부족", cls: "border-bad/25 bg-bad/10 text-bad", Icon: CircleAlert },
  link_not_in_results: { label: "검색 결과에 없는 링크", cls: "border-bad/25 bg-bad/10 text-bad", Icon: CircleAlert },
}

function VerdictBadge({ verdict }: { verdict: Verdict }) {
  const v = VERDICT[verdict] ?? VERDICT.unverified
  return <Badge variant="outline" className={v.cls}><v.Icon />{v.label}</Badge>
}

const ext = { target: "_blank", rel: "noopener noreferrer" }

// 남은 텍스트 안의 http(s) 주소만 링크로 바꾼다
function autolink(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = []
  const re = /https?:\/\/[^\s)\]]+/g
  let last = 0, m: RegExpExecArray | null
  while ((m = re.exec(text))) {
    out.push(text.slice(last, m.index))
    out.push(<a key={key + m.index} href={m[0]} {...ext} className="underline underline-offset-2 break-all">{m[0]}</a>)
    last = m.index + m[0].length
  }
  out.push(text.slice(last))
  return out
}

// 답변 에이전트가 쓰는 인용 꼴 "[회사] 글 제목(https://...)" 을 출처 번호 칩으로 바꾼다. 꼴이 다르면 주소만 링크.
function SentenceText({ text, sources }: { text: string; sources: Source[] }) {
  const body = text.replace(/^\s*[-•]\s+/, "")
  const out: ReactNode[] = []
  const re = /\[([^[\]]+)\]\s*([^[\]]*?)\((https?:\/\/[^\s)]+)\)/g
  let last = 0, m: RegExpExecArray | null
  while ((m = re.exec(body))) {
    out.push(...autolink(body.slice(last, m.index), "t" + m.index))
    const n = sources.findIndex(s => s.url === m![3]) + 1
    out.push(
      <a key={"c" + m.index} href={m[3]} {...ext} title={m[2].trim() || m[3]}
        className="mx-0.5 inline-flex items-center gap-1 rounded-md border bg-secondary px-1.5 py-px align-baseline text-xs font-medium text-secondary-foreground no-underline hover:bg-accent hover:border-ring/40">
        {n > 0 && <span className="tabular-nums text-muted-foreground">{n}</span>}
        {m[1]}
      </a>,
    )
    last = m.index + m[0].length
  }
  out.push(...autolink(body.slice(last), "e"))
  return <>{out}</>
}

const CITE = /\[([^[\]]+)\]\s*([^[\]]*?)\((https?:\/\/[^\s)]+)\)/g
const LABEL = /^(상황|한 일|결과)\s*[:：]\s*/

type Row = { label: string; text: string; s: Sentence }
type Case = { url: string; company: string; title: string; lang?: string; rows: Row[] }

// 문장을 인용한 글(URL)별로 묶는다. 답변 에이전트 형식: "- 상황: … [회사] 제목(url)". 링크 없는 문장(요약)은 lead 로.
function groupCases(kept: Sentence[], sources: Source[]): { lead: Sentence[]; cases: Case[] } {
  const lead: Sentence[] = [], cases: Case[] = []
  for (const s of kept) {
    const cites = [...s.text.matchAll(CITE)]
    const c = cites[cites.length - 1]
    if (!c) { lead.push(s); continue }
    const body = s.text.replace(CITE, "").replace(/^\s*[-•]\s+/, "").trim()
    const label = body.match(LABEL)?.[1] ?? ""
    let k = cases.find(x => x.url === c[3])
    if (!k) {
      const src = sources.find(x => x.url === c[3])
      k = { url: c[3], company: src?.company || c[1], title: src?.title || c[2].trim() || c[3], lang: src?.lang, rows: [] }
      cases.push(k)
    }
    k.rows.push({ label, text: body.replace(LABEL, ""), s })
  }
  return { lead, cases }
}

function host(url: string) {
  try { return new URL(url).hostname.replace(/^www\./, "") } catch { return url }
}

function AnswerCard({ question, result, sample }: { question: string; result: Result; sample?: boolean }) {
  const rows = result.sentences ?? []
  const sources = result.sources ?? []
  const kept = rows.filter(s => s.kept)
  const dropped = rows.filter(s => !s.kept)
  const { lead, cases } = groupCases(kept, sources)
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <div className="flex items-start gap-3 border-b bg-muted/50 px-4 py-3.5 sm:px-6">
        <span className="mt-0.5 shrink-0 text-xs font-semibold text-muted-foreground">Q</span>
        <p className="min-w-0 flex-1 text-[0.95rem] font-medium leading-relaxed">{question}</p>
        {sample && <Badge variant="secondary" className="mt-0.5">예시</Badge>}
      </div>

      <div className="px-4 py-5 sm:px-6">
        {result.verified === false && (
          <Alert className="mb-4 border-warn/30 bg-warn/5 text-warn">
            <CircleHelp />
            <AlertTitle className="line-clamp-none">검증 없이 답했습니다</AlertTitle>
            <AlertDescription className="text-warn/90">근거 검증 에이전트가 응답하지 않았습니다. 아래 문장은 출처를 직접 확인해 주세요.</AlertDescription>
          </Alert>
        )}

        {kept.length === 0 ? (
          <p className="whitespace-pre-wrap leading-relaxed">{autolink(result.answer || "(빈 답)", "a")}</p>
        ) : (
          <>
            {lead.map((s, i) => (
              <div key={i} className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
                <p className="min-w-0 text-[1.02rem] font-medium leading-relaxed"><SentenceText text={s.text} sources={sources} /></p>
                {!result.verified && <span className="shrink-0 sm:mt-0.5"><VerdictBadge verdict={s.verdict} /></span>}
              </div>
            ))}
            <ol className="space-y-3">
              {cases.map((c, i) => (
                <li key={c.url} className="overflow-hidden rounded-lg border">
                  <div className="flex items-start gap-3 border-b bg-muted/40 px-3.5 py-3">
                    <span className="flex size-6 shrink-0 items-center justify-center rounded-md bg-primary text-xs font-semibold tabular-nums text-primary-foreground">{i + 1}</span>
                    <div className="min-w-0 flex-1">
                      <div className="text-sm font-semibold leading-snug">{c.title}</div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">
                        <span className="truncate">{[c.company, host(c.url)].filter(Boolean).join(" · ")}</span>
                        {c.lang && <span className="shrink-0 rounded border px-1 uppercase">{c.lang}</span>}
                      </div>
                    </div>
                  </div>
                  <dl className="divide-y px-3.5">
                    {c.rows.map((r, j) => (
                      <div key={j} className={cn("grid gap-x-3 gap-y-1.5 py-3", r.label
                        ? "grid-cols-[3.25rem_minmax(0,1fr)] sm:grid-cols-[3.25rem_minmax(0,1fr)_auto]"
                        : "grid-cols-1 sm:grid-cols-[minmax(0,1fr)_auto]")}>
                        {r.label && <dt className="pt-0.5 text-xs font-semibold text-muted-foreground">{r.label}</dt>}
                        <dd className="leading-relaxed">{autolink(r.text, "r" + j)}</dd>
                        <dd className={cn("sm:pt-0.5", r.label && "col-start-2 sm:col-start-3")}><VerdictBadge verdict={r.s.verdict} /></dd>
                      </div>
                    ))}
                  </dl>
                  <a href={c.url} {...ext}
                    className="flex items-center justify-between gap-2 border-t px-3.5 py-2.5 text-sm font-medium no-underline outline-none transition-colors hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50">
                    원문에서 더 보기<ExternalLink className="size-3.5 text-muted-foreground" />
                  </a>
                </li>
              ))}
            </ol>
          </>
        )}

        {dropped.length > 0 && (
          <Collapsible className="mt-4 rounded-lg border bg-muted/40">
            <CollapsibleTrigger className="group flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-3.5 py-2.5 text-left text-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50">
              <span>근거가 부족해 뺀 문장 <b className="font-semibold text-foreground">{dropped.length}개</b></span>
              <ChevronDown className="size-4 transition-transform group-data-[state=open]:rotate-180" />
            </CollapsibleTrigger>
            <CollapsibleContent>
              <ul className="divide-y border-t px-3.5 text-sm">
                {dropped.map((s, i) => (
                  <li key={i} className="space-y-1.5 py-3">
                    <p className="leading-relaxed text-muted-foreground line-through decoration-muted-foreground/40"><SentenceText text={s.text} sources={sources} /></p>
                    <div className="flex flex-wrap items-start gap-x-2 gap-y-1">
                      <VerdictBadge verdict={s.verdict} />
                      {s.reason && <span className="min-w-0 flex-1 basis-56 leading-relaxed">{s.reason}</span>}
                    </div>
                  </li>
                ))}
              </ul>
            </CollapsibleContent>
          </Collapsible>
        )}
      </div>

    </Card>
  )
}

function PendingCard({ question }: { question: string }) {
  return (
    <Card className="gap-0 overflow-hidden py-0" aria-busy="true">
      <div className="flex items-start gap-3 border-b bg-muted/50 px-4 py-3.5 sm:px-6">
        <span className="mt-0.5 shrink-0 text-xs font-semibold text-muted-foreground">Q</span>
        <p className="min-w-0 flex-1 text-[0.95rem] font-medium leading-relaxed">{question}</p>
      </div>
      <div className="space-y-3 px-4 py-5 sm:px-6">
        <p className="text-sm text-muted-foreground" role="status">글을 찾고, 답을 쓰고, 문장마다 근거를 확인하는 중입니다…</p>
        <Skeleton className="h-4 w-11/12" />
        <Skeleton className="h-4 w-4/5" />
        <Skeleton className="h-4 w-2/3" />
      </div>
    </Card>
  )
}

const STEPS = [
  { Icon: FileSearch, title: "사례를 찾습니다", body: "국내외 기업 기술 블로그 9,384편에서 한국어와 영어 검색어로 질문과 가까운 글을 찾습니다." },
  { Icon: PenLine, title: "찾은 글로만 답합니다", body: "답변 에이전트가 검색된 글을 근거로 답을 쓰고, 문장마다 출처 링크를 붙입니다." },
  { Icon: ShieldCheck, title: "문장마다 검증합니다", body: "별도의 검증 에이전트가 문장별로 근거를 확인합니다. 근거가 부족한 문장은 빼고 이유를 보여 줍니다." },
]

export default function App() {
  const [token, setToken] = useState<string | null>(() => sessionStorage.getItem("idtoken"))
  const [me, setMe] = useState<{ email: string; remaining: number } | null>(null)
  const [notice, setNotice] = useState("")
  const [samples, setSamples] = useState<Sample[]>([])
  const [sampleIdx, setSampleIdx] = useState(0)
  const [turns, setTurns] = useState<Turn[]>([])
  const [question, setQuestion] = useState("")
  const [busy, setBusy] = useState(false)
  const gbtn = useRef<HTMLDivElement>(null)
  const turnId = useRef(0)

  const logout = useCallback((msg = "") => {
    sessionStorage.removeItem("idtoken")
    setToken(null); setMe(null); setNotice(msg)
  }, [])

  // 비로그인 미리보기 예시 (횟수 차감 없음)
  useEffect(() => {
    fetch("/api/samples").then(r => (r.ok ? r.json() : { samples: [] })).then(d => setSamples(d.samples ?? [])).catch(() => {})
  }, [])

  // 로그인 확인 + 남은 횟수
  useEffect(() => {
    if (!token) return
    let stale = false
    api<{ email: string; remaining: number }>("/api/me", token)
      .then(d => { if (!stale) { setMe(d); setNotice("") } })
      .catch(e => { if (!stale) logout(e instanceof ApiError && e.status !== 401 ? e.message : "") })
    return () => { stale = true }
  }, [token, logout])

  // Google Identity Services 버튼
  useEffect(() => {
    if (token || !CLIENT_ID) return
    const render = () => {
      if (!window.google?.accounts || !gbtn.current) return
      window.google.accounts.id.initialize({
        client_id: CLIENT_ID,
        callback: (resp: { credential: string }) => { sessionStorage.setItem("idtoken", resp.credential); setToken(resp.credential) },
      })
      window.google.accounts.id.renderButton(gbtn.current, { theme: "outline", size: "large", shape: "pill", locale: "ko" })
    }
    if (window.google?.accounts) { render(); return }
    let s = document.querySelector<HTMLScriptElement>("script[data-gsi]")
    if (!s) {
      s = document.createElement("script")
      s.src = "https://accounts.google.com/gsi/client"; s.async = true; s.dataset.gsi = "1"
      document.head.append(s)
    }
    s.addEventListener("load", render)
    return () => s.removeEventListener("load", render)
  }, [token])

  async function ask() {
    const q = question.trim()
    if (!q || !token || busy) return
    const id = ++turnId.current
    setBusy(true); setQuestion("")
    setTurns(t => [{ id, question: q }, ...t])
    const done = (patch: Partial<Turn>) => setTurns(t => t.map(x => (x.id === id ? { ...x, ...patch } : x)))
    try {
      const r = await api<Result>("/api/chat", token, { question: q })
      done({ result: r })
      if (typeof r.remaining === "number") setMe(m => m && { ...m, remaining: r.remaining! })
    } catch (e) {
      const err = e instanceof ApiError ? e : new ApiError("요청이 실패했습니다. 잠시 뒤 다시 시도해 주세요", 0)
      done({ error: err.message })
      setQuestion(q)
      if (err.status === 401) logout(err.message)
    } finally { setBusy(false) }
  }

  const signedIn = !!(token && me)
  const out = signedIn && me!.remaining <= 0
  const sample = samples[sampleIdx]

  return (
    <div className="min-h-dvh">
      <header className="sticky top-0 z-20 border-b bg-background/80 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-3 px-4">
          <a href="/" className="flex items-center gap-2 font-semibold tracking-tight no-underline">
            <span className="flex size-7 items-center justify-center rounded-lg bg-primary text-primary-foreground"><BookOpenText className="size-4" /></span>
            <span>기술 블로그 사례 검색</span>
          </a>
          {signedIn ? (
            <div className="flex min-w-0 items-center gap-2">
              <span className="hidden truncate text-sm text-muted-foreground sm:inline">{me!.email}</span>
              <Badge variant={out ? "outline" : "secondary"} className={cn(out && "border-bad/25 bg-bad/10 text-bad")}>오늘 남은 질문 {me!.remaining}회</Badge>
              <Button variant="ghost" size="icon" aria-label="로그아웃" title="로그아웃"
                onClick={() => { window.google?.accounts?.id.disableAutoSelect(); logout() }}><LogOut /></Button>
            </div>
          ) : (
            <Button asChild variant="outline" size="sm"><a href="#ask">로그인하고 질문하기</a></Button>
          )}
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 pb-20">
        {/* 넓은 화면: 왼쪽에 답변(예시·내 질문), 오른쪽에 소개·질문 입력(스크롤해도 고정). 좁은 화면: 위에서 아래로 한 줄 */}
        <div className="grid gap-x-12 gap-y-10 pt-10 lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)] lg:pt-16">
          <div className="lg:sticky lg:top-24 lg:order-2 lg:self-start">
            <section>
              <Badge variant="outline" className="mb-5 text-muted-foreground">기업 기술 블로그 9,384편 · 한국어·영어</Badge>
              <h1 className="text-balance text-3xl font-bold leading-tight tracking-tight sm:text-4xl sm:leading-[1.2] xl:text-[2.75rem]">
                같은 문제를 먼저 겪은 팀은 어떻게 풀었을까요
              </h1>
              <p className="mt-4 max-w-xl text-pretty text-base leading-relaxed text-muted-foreground sm:text-lg">
                겪고 있는 문제를 적으면 기술 블로그에서 비슷한 사례를 찾아 출처와 함께 답합니다. 답의 문장마다 근거를 따로 검증합니다.
              </p>
            </section>

            <section id="ask" className="mt-8 scroll-mt-24">
          <Card className="gap-0 py-0 shadow-md focus-within:border-ring/60">
            <Textarea
              value={question} maxLength={MAX_QUESTION} disabled={!signedIn || out} rows={3}
              onChange={e => setQuestion(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); ask() } }}
              aria-label="질문"
              placeholder={!signedIn ? "로그인하면 여기에 직접 질문할 수 있습니다" : out ? "오늘 질문 횟수를 다 썼습니다. 자정(서울 기준)에 초기화됩니다" : "예: 카프카 클러스터를 무중단으로 옮긴 사례"}
              className="min-h-24 resize-none rounded-xl border-0 px-4 pt-4 text-base shadow-none focus-visible:ring-0 md:text-base"
            />
            <div className="flex flex-wrap items-center justify-between gap-3 px-4 pb-3.5 pt-1">
              {signedIn ? (
                <>
                  <span className="text-xs tabular-nums text-muted-foreground">{question.length} / {MAX_QUESTION} · Enter로 보내기</span>
                  <Button onClick={ask} disabled={busy || out || !question.trim()} className="rounded-full">
                    {busy ? "답하는 중…" : "질문하기"}<ArrowUp />
                  </Button>
                </>
              ) : (
                <>
                  <span className="text-sm text-muted-foreground">Google 계정으로 로그인하면 하루 10회까지 질문할 수 있습니다.</span>
                  {CLIENT_ID ? <div ref={gbtn} className="min-h-10" /> : <span className="text-sm text-muted-foreground">로그인 설정이 없습니다.</span>}
                </>
              )}
            </div>
          </Card>
          {notice && (
            <Alert variant="destructive" className="mt-3"><CircleAlert /><AlertDescription>{notice}</AlertDescription></Alert>
          )}
            </section>
          </div>

          <div className="min-w-0 space-y-10">
            {turns.length > 0 && (
              <section className="space-y-4" aria-live="polite">
                <h2 className="text-lg font-semibold tracking-tight">내 질문</h2>
            {turns.map(t => t.result ? <AnswerCard key={t.id} question={t.question} result={t.result} />
              : t.error ? (
                <Alert key={t.id} variant="destructive">
                  <CircleAlert />
                  <AlertTitle className="line-clamp-none">{t.question}</AlertTitle>
                  <AlertDescription>{t.error}</AlertDescription>
                </Alert>
              ) : <PendingCard key={t.id} question={t.question} />)}
              </section>
            )}

            {sample && (
              <section id="preview" className="scroll-mt-24">
            <div className="mb-4">
              <h2 className="text-lg font-semibold tracking-tight">{turns.length > 0 ? "예시 답변" : "이런 답을 받습니다"}</h2>
              <p className="mt-1 text-sm text-muted-foreground">실제로 서비스가 낸 답변입니다. 로그인 없이 볼 수 있고 횟수도 차감되지 않습니다.</p>
            </div>
            <div className="mb-3 flex flex-col gap-2 sm:flex-row" role="tablist" aria-label="예시 질문">
              {samples.map((s, i) => (
                <button key={i} type="button" role="tab" aria-selected={i === sampleIdx} onClick={() => setSampleIdx(i)}
                  className={cn(
                    "min-w-0 flex-1 cursor-pointer rounded-lg border px-3.5 py-2.5 text-left text-sm leading-snug outline-none transition-colors focus-visible:ring-[3px] focus-visible:ring-ring/50",
                    i === sampleIdx ? "border-primary bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-accent hover:text-accent-foreground",
                  )}>
                  <span className="line-clamp-2">{s.question}</span>
                </button>
              ))}
            </div>
            <AnswerCard key={sampleIdx} question={sample.question} result={sample} sample />
              </section>
            )}
          </div>
        </div>

        <section className="mt-16">
          <h2 className="text-lg font-semibold tracking-tight">답이 만들어지는 과정</h2>
          <ol className="mt-4 grid gap-3 sm:grid-cols-3">
            {STEPS.map(({ Icon, title, body }, i) => (
              <li key={title} className="rounded-xl border p-4">
                <div className="flex items-center gap-2 text-sm font-semibold">
                  <span className="flex size-7 items-center justify-center rounded-lg bg-secondary"><Icon className="size-4" /></span>
                  <span className="text-muted-foreground tabular-nums">{i + 1}</span>{title}
                </div>
                <p className="mt-2.5 text-sm leading-relaxed text-muted-foreground">{body}</p>
              </li>
            ))}
          </ol>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border bg-muted/40 px-4 py-3 text-sm text-muted-foreground">
            <span className="flex items-center gap-1.5"><VerdictBadge verdict="supported" />인용한 글에서 확인된 문장</span>
            <span className="flex items-center gap-1.5"><VerdictBadge verdict="insufficient" />답에서 뺀 문장</span>
            <span className="flex items-center gap-1.5"><VerdictBadge verdict="unverified" />검증을 못 한 문장</span>
          </div>
        </section>

        {!signedIn && (
          <section className="mt-14 flex flex-col items-center gap-4 rounded-2xl border bg-muted/40 px-6 py-10 text-center">
            <h2 className="text-balance text-xl font-semibold tracking-tight">지금 겪는 문제로 직접 물어보세요</h2>
            <InteractiveHoverButton onClick={() => document.getElementById("ask")?.scrollIntoView()}>질문하러 가기</InteractiveHoverButton>
          </section>
        )}
      </main>

      <footer className="border-t">
        <div className="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-6 text-xs text-muted-foreground sm:flex-row sm:justify-between">
          <span>질문은 사용자당 하루 10회, 서비스 전체 하루 60회까지 받습니다. 서울 기준 자정에 초기화됩니다.</span>
          <a href="/assets/licenses.txt" className="shrink-0 underline underline-offset-2">UI: ObsidianUI (MIT)</a>
        </div>
      </footer>
    </div>
  )
}
