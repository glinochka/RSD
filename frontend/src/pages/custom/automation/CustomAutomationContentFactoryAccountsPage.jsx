import React, { useCallback, useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import CustomSelect from '../../../components/CustomSelect';
import customService from '../../../services/customService';
import { NAVIGATION_ROUTES } from '../../../config/constants';
import { CF_LOGIN, CF_PLATFORMS, accountStatusLabel, formatWhen } from './contentFactoryLabels';
import '../../../styles/customAccountManager.css';
import '../../../styles/projectSettingsPage.css';
import '../../../styles/customSolutionNav.css';
import '../../../styles/customContentFactory.css';

const emptyForm = {
  platform: 'youtube',
  display_name: '',
  handle: '',
  external_id: '',
  access_token: '',
  refresh_token: '',
  ig_user_id: '',
  board_id: '',
  group_id: '',
};

const CustomAutomationContentFactoryAccountsPage = () => {
  const { id } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const [accounts, setAccounts] = useState([]);
  const [oauthReady, setOauthReady] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadAccounts = useCallback(async () => {
    const data = await customService.getContentFactoryAccounts(id);
    setAccounts(data.items || []);
    setOauthReady(Boolean(data.youtube_oauth_ready));
  }, [id]);

  useEffect(() => {
    loadAccounts().catch((err) => setError(err.message || 'Не удалось загрузить аккаунты'));
  }, [loadAccounts]);

  useEffect(() => {
    const youtube = searchParams.get('youtube');
    if (!['connected', 'no_proxy', 'channel_unverified', 'channel_mismatch'].includes(youtube)) {
      return;
    }
    if (youtube === 'connected') {
      setMessage('Канал YouTube подключён');
    } else if (youtube === 'channel_unverified') {
      setError('YouTube не подтвердил канал. Повторите подключение позднее.');
    } else if (youtube === 'channel_mismatch') {
      setError('Выбран другой канал YouTube. Повторите подключение с нужным каналом.');
    } else {
      setError('Нет свободного прокси. Запрос к YouTube не отправлялся.');
    }
    const next = new URLSearchParams(searchParams);
    next.delete('youtube');
    next.delete('account_id');
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);

  const credentialsFor = () => {
    const credentials = {};
    for (const name of ['access_token', 'refresh_token', 'ig_user_id', 'board_id', 'group_id']) {
      const value = form[name].trim();
      if (value) {
        credentials[name] = value;
      }
    }
    return credentials;
  };

  const handleConnect = async (event) => {
    event.preventDefault();
    const credentials = credentialsFor();
    const login = CF_LOGIN[form.platform];
    if (form.platform === 'youtube' && !credentials.refresh_token && !credentials.access_token) {
      setError('YouTube: вставьте refresh token или access token, либо пройдите OAuth');
      return;
    }
    if (login?.access && form.platform !== 'youtube' && !credentials.access_token) {
      setError('Нужен уже выданный access token. Пароль и cookie браузера не подходят.');
      return;
    }
    if (form.platform === 'instagram' && !credentials.ig_user_id) {
      setError('Instagram: нужны access token и Instagram User ID');
      return;
    }
    if (form.platform === 'pinterest' && !credentials.board_id) {
      setError('Pinterest: нужны access token и board_id');
      return;
    }
    if (form.platform === 'vk' && !credentials.group_id) {
      setError('VK Клипы: нужен пользовательский токен и id сообщества');
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await customService.connectContentFactoryAccount(id, {
        platform: form.platform,
        display_name: form.display_name,
        handle: form.handle,
        external_id: form.external_id || form.ig_user_id || form.group_id,
        credentials,
      });
      setForm({ ...emptyForm, platform: form.platform });
      setMessage('Аккаунт подключён и поставлен на прогрев');
      await loadAccounts();
    } catch (err) {
      setError(err.message || 'Не удалось подключить');
    } finally {
      setBusy(false);
    }
  };

  const handleYoutubeOauth = async (accountId) => {
    setBusy(true);
    setError(null);
    try {
      const returnUrl = `${window.location.origin}${NAVIGATION_ROUTES.CUSTOM_AUTOMATION_CONTENT_FACTORY_ACCOUNTS(id)}`;
      const data = await customService.startContentFactoryYoutubeOauth(id, returnUrl, accountId);
      if (data.auth_url) {
        window.location.assign(data.auth_url);
        return;
      }
      setError('OAuth URL не получен');
    } catch (err) {
      setError(err.message || 'OAuth недоступен');
    } finally {
      setBusy(false);
    }
  };

  const patchAccount = async (accountId, payload, okMessage) => {
    setBusy(true);
    setError(null);
    try {
      await customService.updateContentFactoryAccount(id, accountId, payload);
      setMessage(okMessage);
      await loadAccounts();
    } catch (err) {
      setError(err.message || 'Не удалось обновить аккаунт');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (accountId) => {
    if (!window.confirm('Отключить этот аккаунт от завода?')) {
      return;
    }
    setBusy(true);
    try {
      await customService.deleteContentFactoryAccount(id, accountId);
      await loadAccounts();
    } catch (err) {
      setError(err.message || 'Не удалось удалить');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ubt-page">
      <div className="ubt-hero">
        <div>
          <h1>Аккаунты контент-завода</h1>
          <p>
            Новый аккаунт ждёт календарную паузу перед первым боевым постом. Завод не листает ленту и не ставит лайки.
            Первые 3 дня после автопрогрева — не больше одного поста в сутки, затем лимит растёт. Если аккаунт уже живой, отметьте это: потолок снимется.
          </p>
        </div>
        <Link className="acc-btn acc-btn--ghost" to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_CONTENT_FACTORY(id)}>
          Результаты
        </Link>
      </div>

      {message ? <p className="crm-flash">{message}</p> : null}
      {error ? <p className="crm-flash crm-flash--error">{error}</p> : null}

      <div className="cf-grid-2">
        {CF_PLATFORMS.map((item) => (
          <div className="cf-platform-card" key={item.id}>
            <h3>{item.title}</h3>
            <p className="cf-muted">{item.hint}</p>
            <p className="cf-muted">
              Подключено: {accounts.filter((account) => account.platform === item.id).length}
            </p>
          </div>
        ))}
      </div>

      <form className="ubt-panel" onSubmit={handleConnect}>
        <div className="ubt-panel-header">
          <div>
            <h2>Подключить аккаунт</h2>
            <p>{CF_LOGIN[form.platform]?.note}</p>
          </div>
        </div>
        <div className="cf-form-grid">
          <div className="form-group">
            <label htmlFor="cf-platform">Площадка</label>
            <CustomSelect
              id="cf-platform"
              value={form.platform}
              options={CF_PLATFORMS.map((item) => ({ value: item.id, label: item.title }))}
              onChange={(event) => {
                const platform = event.target.value;
                setForm((current) => ({
                  ...current,
                  platform,
                  refresh_token: CF_LOGIN[platform]?.refresh ? current.refresh_token : '',
                }));
              }}
            />
          </div>
          <div className="form-group">
            <label htmlFor="cf-name">Название</label>
            <input
              id="cf-name"
              value={form.display_name}
              onChange={(event) => setForm((current) => ({ ...current, display_name: event.target.value }))}
              placeholder="Канал / бренд"
            />
          </div>
          <div className="form-group">
            <label htmlFor="cf-handle">Хэндл</label>
            <input
              id="cf-handle"
              value={form.handle}
              onChange={(event) => setForm((current) => ({ ...current, handle: event.target.value }))}
              placeholder="@channel"
            />
          </div>
          <div className="form-group">
            <label htmlFor="cf-token">Access token</label>
            <input
              id="cf-token"
              type="password"
              value={form.access_token}
              onChange={(event) => setForm((current) => ({ ...current, access_token: event.target.value }))}
              autoComplete="off"
            />
          </div>
          {CF_LOGIN[form.platform]?.refresh ? (
            <div className="form-group">
              <label htmlFor="cf-refresh">Refresh token</label>
              <input
                id="cf-refresh"
                type="password"
                value={form.refresh_token}
                onChange={(event) => setForm((current) => ({ ...current, refresh_token: event.target.value }))}
                autoComplete="off"
                placeholder={form.platform === 'youtube' ? 'Чтобы обновлять access' : 'Если площадка его отдала'}
              />
            </div>
          ) : null}
          {form.platform === 'instagram' ? (
            <div className="form-group">
              <label htmlFor="cf-ig">Instagram User ID</label>
              <input
                id="cf-ig"
                value={form.ig_user_id}
                onChange={(event) => setForm((current) => ({ ...current, ig_user_id: event.target.value }))}
              />
            </div>
          ) : null}
          {form.platform === 'vk' ? (
            <div className="form-group">
              <label htmlFor="cf-group">ID сообщества</label>
              <input
                id="cf-group"
                value={form.group_id}
                onChange={(event) => setForm((current) => ({ ...current, group_id: event.target.value }))}
                placeholder="123456789 или club123456789"
              />
            </div>
          ) : null}
          {form.platform === 'pinterest' ? (
            <div className="form-group">
              <label htmlFor="cf-board">Board ID</label>
              <input
                id="cf-board"
                value={form.board_id}
                onChange={(event) => setForm((current) => ({ ...current, board_id: event.target.value }))}
              />
            </div>
          ) : null}
        </div>
        <div className="cf-actions">
          <button type="submit" className="btn btn-black" disabled={busy}>Подключить</button>
          {form.platform === 'youtube' && oauthReady ? (
            <button type="button" className="btn btn-outline" onClick={() => handleYoutubeOauth()} disabled={busy}>
              YouTube OAuth
            </button>
          ) : null}
        </div>
      </form>

      <div className="ubt-panel">
        <div className="ubt-panel-header">
          <h2>Подключённые</h2>
        </div>
        {accounts.length === 0 ? (
          <p className="ubt-empty">Пока нет аккаунтов — завод сможет генерировать, но публиковать будет некуда.</p>
        ) : (
          <div className="cf-video-list">
            {accounts.map((account) => {
              const percent = account.warmup?.percent || 0;
              return (
                <div className="cf-account-card" key={account.id}>
                  <div className="ubt-panel-header">
                    <div>
                      <h3>{account.display_name || account.handle || account.platform}</h3>
                      <p>{account.platform} {account.handle ? `· ${account.handle}` : ''}</p>
                    </div>
                    <span className={`cf-tag${account.status === 'shadow_risk' || account.status === 'restricted' ? ' cf-tag--danger' : !account.proxy_ok || account.credential_mode === 'access_only' || account.credential_mode === 'missing' || account.credential_mode === 'expired' || (account.credential_mode === 'refresh' && account.last_error) ? ' cf-tag--warn' : account.status === 'ready' ? ' cf-tag--ok' : ' cf-tag--warn'}`}>
                      {accountStatusLabel(account.status)}
                    </span>
                  </div>
                  <p className={account.proxy_ok ? 'cf-muted' : 'form-hint form-hint--error'}>
                    Прокси: {account.proxy_label || 'Нет прокси'}
                  </p>
                  {account.credential_note ? <p className="cf-muted">{account.credential_note}</p> : null}
                  <p className="cf-muted">Прогрев {percent}% · {account.warmup?.actions_done || 0}/{account.warmup?.actions_required || 0} действий · осталось дней: {account.warmup?.days_left ?? '—'}</p>
                  <div className="cf-bar"><span style={{ width: `${percent}%` }} /></div>
                  <div className="cf-meta">
                    <span>Здоровье {account.health_score}</span>
                    <span>Слотов занято сегодня: {account.posts_today}</span>
                    <span>Последний пост: {formatWhen(account.last_posted_at)}</span>
                  </div>
                  {(account.warmup_events || []).length ? (
                    <div>
                      <p className="cf-muted">Последние действия прогрева</p>
                      {(account.warmup_events || []).slice(0, 4).map((event) => (
                        <p key={event.id} className="cf-muted">{formatWhen(event.created_at)} · {event.detail || event.action_type}</p>
                      ))}
                    </div>
                  ) : (
                    <p className="cf-muted">Журнал появится после тиков планировщика. Это только счётчик паузы, не действия в приложении площадки.</p>
                  )}
                  {account.last_error ? <p className="form-hint form-hint--error">{account.last_error}</p> : null}
                  <div className="cf-actions">
                    {account.platform === 'youtube' && oauthReady ? (
                      <button type="button" className="acc-btn acc-btn--ghost" disabled={busy} onClick={() => handleYoutubeOauth(account.id)}>
                        Переподключить YouTube
                      </button>
                    ) : null}
                    {account.warmup && !account.warmup.complete ? (
                      <button type="button" className="acc-btn acc-btn--ghost" disabled={busy} onClick={() => patchAccount(account.id, { mark_warmed: true }, 'Аккаунт отмечен как уже живой')}>
                        Уже живой
                      </button>
                    ) : null}
                    {account.status === 'paused' ? (
                      <button type="button" className="acc-btn acc-btn--ghost" disabled={busy} onClick={() => patchAccount(account.id, { resume: true }, 'Аккаунт снят с паузы')}>
                        Снять паузу
                      </button>
                    ) : (
                      <button type="button" className="acc-btn acc-btn--ghost" disabled={busy} onClick={() => patchAccount(account.id, { pause: true }, 'Аккаунт на паузе')}>
                        Пауза
                      </button>
                    )}
                    <button type="button" className="acc-btn acc-btn--ghost" disabled={busy} onClick={() => handleDelete(account.id)}>
                      Отключить
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};

export default CustomAutomationContentFactoryAccountsPage;
