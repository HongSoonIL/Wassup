import { csrfToken } from './chat'
import { SectionTitle } from './PageParts'
import './account-settings.css'

export type AccountSettingsData = {
  consent_date: string | null
  ai_notice: string
  invite_only: boolean
  usage_time_alert: boolean
  has_recovery_code: boolean
  recovery_version: string
  panel: string
  errors: Record<string, string[]>
  notices: string[]
}

export default function AccountSettings({ username, settings }: { username: string; settings: AccountSettingsData }) {
  const token = <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken()}/>
  const loginName = <input hidden readOnly type="text" name="username" value={username} autoComplete="username"/>
  function fieldError(field: string) {
    const errors = settings.errors[field]
    return errors && <p id={field + '-error'} role="alert">{errors.join(' ')}</p>
  }
  function passwordField(name: string, label: string, current = false) {
    const invalid = Boolean(settings.errors[name])
    return <div className="account-field">
      <label htmlFor={name}>{label}</label>
      <input id={name} name={name} type="password" autoComplete={current ? 'current-password' : 'new-password'}
        required aria-invalid={invalid} aria-describedby={invalid ? name + '-error' : undefined}/>
      {fieldError(name)}
    </div>
  }
  return <div className="account-settings">
    {settings.notices.map(notice => <p role="status" className="account-notice" key={notice}>{notice}</p>)}
    <section className="me-panel" aria-labelledby="login-account">
      <SectionTitle id="login-account">로그인 계정</SectionTitle>
      <div className="account-login"><p>{username}</p>
        <form method="post" action="/logout/">{token}<button className="people-secondary">로그아웃</button></form>
      </div>
      <details open={settings.panel === 'password'}>
        <summary>비밀번호 변경</summary>
        <form method="post" action="/me/settings/password/" className="me-form">{token}{loginName}
          {settings.has_recovery_code && <p>비밀번호를 변경하면 기존 복구 코드도 만료돼요.</p>}
          {passwordField('old_password', '현재 비밀번호', true)}
          {passwordField('new_password1', '새 비밀번호')}
          {passwordField('new_password2', '새 비밀번호 확인')}
          <div className="me-actions"><button className="people-primary">비밀번호 변경하기</button></div>
        </form>
      </details>
      <details open={settings.panel === 'recovery'}>
        <summary>비밀번호 복구 코드</summary>
        <form method="post" action="/me/settings/recovery-code/" className="me-form">{token}{loginName}
          <input type="hidden" name="recovery_version" value={settings.recovery_version}/>
          <p>비밀번호를 잊었을 때 아이디와 함께 사용하는 일회용 코드예요. 미리 발급받아 본인만 접근할 수 있는 곳에 보관해 주세요.</p>
          {settings.has_recovery_code && <p>이미 발급된 코드가 있어요. 새 코드를 발급하면 기존 코드는 만료돼요.</p>}
          {passwordField('recovery_password', '코드를 발급받을 계정의 현재 비밀번호', true)}
          <div className="me-actions"><button className="people-secondary">{settings.has_recovery_code ? '새 복구 코드로 교체' : '복구 코드 발급'}</button></div>
        </form>
      </details>
    </section>
    <section className="me-panel" aria-labelledby="account-notifications">
      <SectionTitle id="account-notifications">이용 시간 알림</SectionTitle>
      <form method="post" action="/me/settings/usage-alert/" className="me-form">{token}
        <input type="hidden" name="usage_time_alert" value="off"/>
        <label className="account-check"><input name="usage_time_alert" type="checkbox" value="on"
          defaultChecked={settings.usage_time_alert} aria-describedby="usage-alert-hint"/>
          오래 대화하면 쉬어 가기 알림</label>
        <p id="usage-alert-hint">이 기기에서 하루 동안 채팅방을 열어 본 시간이 60분이 되면 알려드려요.</p>
        {fieldError('usage_time_alert')}
        <div className="me-actions"><button className="people-secondary">알림 설정 저장</button></div>
      </form>
    </section>
    <section className="me-panel" aria-labelledby="account-data">
      <SectionTitle id="account-data">AI 친구와 내 정보</SectionTitle>
      <p>도현과 서윤은 AI 친구예요. 가입은 만 18세부터 가능하며, 가입할 때 입력한 생년월일 중 연도만 저장해요.</p>
      <p>{settings.ai_notice}</p>
      <p>친구별 대화 기억을 켜면 그 방에서 말한 일정이나 취향을 추출해 다음 대화에 사용해요.</p>
      <a className="account-link" href="/me/?section=memories">친구별 기억 관리</a>
      <p>{settings.consent_date ? <>AI 안내 및 대화 저장 동의일 · <time dateTime={settings.consent_date}>{settings.consent_date}</time></>
        : '이 계정에는 가입 시 동의한 날짜가 기록되어 있지 않아요.'}</p>
    </section>
    <section className="me-panel" aria-labelledby="account-withdrawal">
      <SectionTitle id="account-withdrawal">회원 탈퇴</SectionTitle>
      <details open={settings.panel === 'withdraw'}>
        <summary>계정 삭제 안내 및 탈퇴</summary>
        <form method="post" action="/me/settings/withdraw/" className="me-form">{token}{loginName}
          <p>탈퇴하면 내 프로필과 취향, 친구 관계, 대화와 기억, 개인 게시물, 채팅과 게시물에 직접 올린 사진이 삭제돼요. 탈퇴 후에는 복구할 수 없어요.</p>
          {settings.invite_only && <p>다시 가입하려면 새 초대 코드가 필요해요.</p>}
          {passwordField('current_password', '탈퇴할 계정의 현재 비밀번호', true)}
          <label className="account-check"><input name="confirmation" type="checkbox" value="withdraw" required
            aria-invalid={Boolean(settings.errors.confirmation)}
            aria-describedby={settings.errors.confirmation ? 'confirmation-error' : undefined}/>
            내 계정과 개인 기록을 영구 삭제하는 데 동의해요.</label>
          {fieldError('confirmation')}
          {fieldError('withdraw')}
          <div className="me-actions"><button type="submit" className="people-secondary account-delete">영구 삭제하고 탈퇴하기</button></div>
        </form>
      </details>
    </section>
  </div>
}
