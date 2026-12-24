import type { Asset, FleetPower, JournalPage, Period, Option, Problem, Report, Request, Scope, Series, TaskStatus } from './messages';

export function isProblem(response: unknown): response is Problem;

/** Ошибки API возвращаются как Problem, транспортные сбои отклоняют Promise. */
export interface Client {
  fleetPower(period: Period): Promise<ReadonlyArray<FleetPower> | Problem>;
  objects(): Promise<ReadonlyArray<Asset> | Problem>;
  goals(scope: Scope): Promise<ReadonlyArray<Option> | Problem>;
  journal(scope: Scope, search: string, page: number): Promise<JournalPage | Problem>;
  channels(object_id: string): Promise<ReadonlyArray<Option> | Problem>;
  series(scope: Scope, channels: ReadonlyArray<string>): Promise<ReadonlyArray<Series> | Problem>;
  submit(request: Request): Promise<TaskStatus | Problem>;
  retrieve(run_id: string): Promise<TaskStatus | Problem>;
}

/** Состояние одного экрана. При смене объекта устаревший ответ отбрасывается. */
export type ViewState =
  | { status: 'idle' }
  | { status: 'loading'; run_id: string }
  | { status: 'ready'; report: Report }
  | { status: 'failed'; error: Problem };

/** Отображение полученных данных и навигация по основаниям заключений. */
export interface AnalysisView {
  showOptions(objects: ReadonlyArray<Asset>, goals: ReadonlyArray<Option>): void;
  render(state: ViewState): void;
  showEvidence(report: Report, decision_id: string): void;
}
