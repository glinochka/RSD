import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import FeatureToggle from '../../../components/FeatureToggle';
import customService from '../../../services/customService';
import { NAVIGATION_ROUTES } from '../../../config/constants';
import { CF_STATUS, CF_VIDEO_FILTERS, formatWhen, money } from './contentFactoryLabels';
import '../../../styles/customAccountManager.css';
import '../../../styles/customSolutionNav.css';
import '../../../styles/customNeuro.css';
import '../../../styles/customContentFactory.css';

const MAX_UPLOAD_BYTES = 19 * 1024 * 1024;

const releaseOwnCards = (cards) => {
  cards.forEach((card) => URL.revokeObjectURL(card.preview));
};

const CustomAutomationContentFactoryResultsPage = () => {
  const { id } = useParams();
  const [data, setData] = useState(null);
  const [tokens, setTokens] = useState([]);
  const [videos, setVideos] = useState([]);
  const [openId, setOpenId] = useState(null);
  const [statusFilter, setStatusFilter] = useState('');
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [accounts, setAccounts] = useState([]);
  const [ownKind, setOwnKind] = useState('carousel');
  const [ownAccount, setOwnAccount] = useState('');
  const [ownTitle, setOwnTitle] = useState('');
  const [ownCaption, setOwnCaption] = useState('');
  const [ownCards, setOwnCards] = useState([]);
  const dragIndex = useRef(null);
  const loadSequence = useRef(0);
  const generateKey = useRef(null);
  const uploadKey = useRef(null);
  const previews = useRef([]);

  useEffect(() => {
    previews.current = ownCards;
  }, [ownCards]);

  useEffect(() => () => releaseOwnCards(previews.current), []);

  useEffect(() => {
    generateKey.current = null;
  }, [id]);

  useEffect(() => {
    uploadKey.current = null;
  }, [id, ownAccount, ownKind, ownTitle, ownCaption, ownCards]);

  const loadAll = useCallback(async () => {
    const sequence = ++loadSequence.current;
    const [overview, videoData, tokenData, accountData] = await Promise.all([
      customService.getContentFactory(id),
      customService.getContentFactoryVideos(id, { status: statusFilter || undefined, limit: 40 }),
      customService.getContentFactoryTokens(id),
      customService.getContentFactoryAccounts(id),
    ]);
    if (sequence !== loadSequence.current) {
      return;
    }
    setData(overview);
    setVideos(videoData.items || []);
    setAccounts(accountData.items || []);
    setTokens(tokenData.items || []);
  }, [id, statusFilter]);

  useEffect(() => {
    let mounted = true;
    loadAll()
      .then(() => {
        if (mounted) {
          setError(null);
        }
      })
      .catch((err) => {
        if (mounted) {
          setError(err.message || 'Не удалось загрузить контент-завод');
        }
      });
    return () => {
      mounted = false;
    };
  }, [loadAll]);

  const inFlight = Number(data?.kpis?.in_flight || 0);
  useEffect(() => {
    if (inFlight <= 0) {
      return undefined;
    }
    let active = true;
    let timer;
    const refresh = async () => {
      if (document.visibilityState === 'visible') {
        await loadAll().catch(() => {});
      }
      if (active) {
        timer = window.setTimeout(refresh, 5000);
      }
    };
    timer = window.setTimeout(refresh, 5000);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [inFlight, loadAll]);

  const settings = data?.settings || {};
  const kpis = data?.kpis || {};
  const readiness = data?.readiness || { items: [], can_generate: true };
  const nextSlot = data?.next_slot || {};
  const ownPlatform = accounts.find((account) => String(account.id) === ownAccount)?.platform;
  const ownBytes = ownCards.reduce((total, card) => total + card.file.size, 0);

  const persistEnabled = async (enabled) => {
    if (enabled && !(data?.settings?.product_name || '').trim()) {
      setError('Сначала укажите продукт в настройках');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await customService.updateContentFactorySettings(id, { enabled });
      setMessage(enabled ? 'Автоматическая генерация включена' : 'Автоматическая генерация на паузе. Ручные задачи продолжат работу.');
      await loadAll();
    } catch (err) {
      setError(err.message || 'Не удалось сохранить');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerate = async () => {
    if (data?.readiness && data.readiness.can_generate === false) {
      setError('Заполните бриф в настройках, затем генерируйте');
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      generateKey.current ||= crypto.randomUUID();
      const video = await customService.generateContentFactoryVideo(id, generateKey.current);
      generateKey.current = null;
      setStatusFilter('');
      setMessage(`Ролик #${video.id} принят в очередь`);
      await loadAll();
      setOpenId(video.id);
    } catch (err) {
      setError(err.message || 'Не удалось сгенерировать');
    } finally {
      setBusy(false);
    }
  };

  const addOwnFiles = (fileList) => {
    const incoming = Array.from(fileList || []);
    if (ownCards.length + incoming.length > (ownKind === 'video' ? 1 : 10)) {
      setError(ownKind === 'video' ? 'Загрузите один видеофайл' : 'В карусели может быть до 10 карточек');
      return;
    }
    if (ownBytes + incoming.reduce((total, file) => total + file.size, 0) > MAX_UPLOAD_BYTES) {
      setError('Суммарный размер файлов должен быть не больше 19 МБ');
      return;
    }
    setError(null);
    const added = incoming.map((file) => ({
        id: crypto.randomUUID(),
        name: file.name,
        file,
        preview: URL.createObjectURL(file),
    }));
    setOwnCards((current) => [...current, ...added]);
  };

  const moveOwnCard = (from, to) => {
    if (!Number.isInteger(from) || !Number.isInteger(to) || from === to || to < 0 || to >= ownCards.length) {
      return;
    }
    setOwnCards((current) => {
      const next = [...current];
      const [item] = next.splice(from, 1);
      next.splice(to, 0, item);
      return next;
    });
  };

  const handleOwnPublish = async (event) => {
    event.preventDefault();
    if (!ownAccount) {
      setError('Выберите аккаунт, с которого публиковать');
      return;
    }
    if (ownKind === 'video' && ownCards.length !== 1) {
      setError('Для ролика нужен один видеофайл');
      return;
    }
    if (ownKind === 'carousel' && ownCards.length < 2) {
      setError('Для карусели нужно хотя бы два фото. Порядок карточек — порядок публикации.');
      return;
    }
    if (!ownCaption.trim() && !ownTitle.trim()) {
      setError('Напишите описание');
      return;
    }
    if (!settings.sandbox_mode && ownKind === 'video' && ownPlatform === 'pinterest') {
      setError('Для Pinterest выберите фото-карусель');
      return;
    }
    const body = new FormData();
    body.append('account_id', ownAccount);
    body.append('media_kind', ownKind);
    body.append('title', ownTitle.trim());
    body.append('caption', ownCaption.trim());
    ownCards.forEach((card) => body.append('files', card.file, card.file.name));
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      uploadKey.current ||= crypto.randomUUID();
      const video = await customService.publishContentFactoryOwn(id, body, uploadKey.current);
      setStatusFilter('');
      setMessage(`Материал #${video.id} принят в очередь`);
      releaseOwnCards(ownCards);
      setOwnCards([]);
      setOwnTitle('');
      setOwnCaption('');
      await loadAll();
      setOpenId(video.id);
    } catch (err) {
      setError(err.message || 'Не удалось опубликовать');
    } finally {
      setBusy(false);
    }
  };

  const handleRetry = async (videoId, needsVerification) => {
    if (needsVerification && !window.confirm('Проверьте историю на площадке. Повторить только если материал там отсутствует?')) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const video = await customService.retryContentFactoryVideo(id, videoId, needsVerification);
      setMessage(`Ролик #${video.id} снова в конвейере`);
      await loadAll();
      setOpenId(video.id);
    } catch (err) {
      setError(err.message || 'Не удалось повторить');
    } finally {
      setBusy(false);
    }
  };

  const handleSkip = async (videoId) => {
    setBusy(true);
    setError(null);
    try {
      await customService.skipContentFactoryVideo(id, videoId);
      setMessage('Ролик пропущен');
      await loadAll();
    } catch (err) {
      setError(err.message || 'Не удалось пропустить');
    } finally {
      setBusy(false);
    }
  };

  const toggleVideo = async (video) => {
    if (openId === video.id) {
      setOpenId(null);
      return;
    }
    setOpenId(video.id);
    if (!video.video_url && !video.extra?.slide_urls?.length) {
      return;
    }
    try {
      const latest = await customService.getContentFactoryVideo(id, video.id);
      setVideos((current) => current.map((item) => item.id === latest.id ? latest : item));
    } catch (err) {
      setError(err.message || 'Не удалось обновить ссылки на файлы');
    }
  };

  if (!data && !error) {
    return <div className="ubt-page"><p className="ubt-empty">Загрузка...</p></div>;
  }

  return (
    <div className="ubt-page">
      <div className="ubt-hero">
        <div>
          <h1>ИИ Контент-завод</h1>
          <p>
            Идея, хук, уникализация и постинг идут сами. Аккаунты одной площадки получают разные подписи и файл, между боевыми постами выдерживается пауза. Вы задаёте бриф и площадки —
            {' '}
            <Link to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_CONTENT_FACTORY_SETTINGS(id)}>в настройках</Link>
            .
          </p>
        </div>
        <div className="cf-actions">
          <button type="button" className="acc-btn acc-btn--ghost" onClick={handleGenerate} disabled={busy}>
            Сгенерировать сейчас
          </button>
          <Link className="acc-btn acc-btn--ghost" to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_CONTENT_FACTORY_ACCOUNTS(id)}>
            Аккаунты
          </Link>
        </div>
      </div>

      {message ? <p role="status" className="crm-flash">{message}</p> : null}
      {error ? <p role="alert" className="crm-flash crm-flash--error">{error}</p> : null}

      <form className="ubt-panel" onSubmit={handleOwnPublish}>
        <div className="ubt-panel-header">
          <div>
            <h2>Свой материал</h2>
            <p>Завод не перегенерирует эти файлы. Порядок карточек — порядок публикации. Уходит в тот же публикатор, что и ролики завода.</p>
          </div>
        </div>
        <div className="cf-form-grid">
          <div className="form-group">
            <label htmlFor="cf-own-account">Аккаунт</label>
            <select
              id="cf-own-account"
              value={ownAccount}
              onChange={(event) => setOwnAccount(event.target.value)}
            >
              <option value="">Выберите аккаунт</option>
              {accounts.filter((account) => account.is_enabled).map((account) => (
                <option key={account.id} value={account.id}>
                  {account.platform} · {account.display_name || account.handle || account.id}
                  {account.proxy_ok ? '' : ' · нет прокси'}
                </option>
              ))}
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="cf-own-kind">Что публикуем</label>
            <select
              id="cf-own-kind"
              value={ownKind}
              onChange={(event) => {
                setOwnKind(event.target.value);
                releaseOwnCards(ownCards);
                setOwnCards([]);
              }}
            >
              <option value="carousel">Фото-карусель</option>
              <option value="video">Видео</option>
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="cf-own-title">Заголовок</label>
            <input id="cf-own-title" value={ownTitle} onChange={(event) => setOwnTitle(event.target.value)} />
          </div>
          <div className="form-group">
            <label htmlFor="cf-own-caption">Описание</label>
            <textarea id="cf-own-caption" rows={3} value={ownCaption} onChange={(event) => setOwnCaption(event.target.value)} />
          </div>
        </div>
        <div className="form-group">
          <label htmlFor="cf-own-files">{ownKind === 'video' ? 'Видеофайл' : 'Фото карточек'}</label>
          <input
            id="cf-own-files"
            type="file"
            accept={ownKind === 'video' ? 'video/mp4,video/quicktime,video/webm' : 'image/png,image/jpeg,image/webp'}
            multiple={ownKind === 'carousel'}
            onChange={(event) => {
              addOwnFiles(event.target.files);
              event.target.value = '';
            }}
          />
          <small className="cf-muted">{ownKind === 'video' ? 'Один видеофайл' : 'От 2 до 10 фото'} · {(ownBytes / 1024 / 1024).toFixed(1)} из 19 МБ</small>
        </div>
        {ownCards.length ? (
          <div className="cf-cards">
            {ownCards.map((card, index) => (
              <div
                key={card.id}
                className="cf-card"
                draggable
                onDragStart={() => {
                  dragIndex.current = index;
                }}
                onDragOver={(event) => event.preventDefault()}
                onDrop={() => {
                  moveOwnCard(dragIndex.current, index);
                  dragIndex.current = null;
                }}
              >
                <span className="cf-card-index">{index + 1}</span>
                {card.preview && card.file.type.startsWith('video/') ? (
                  <video className="cf-card-preview" src={card.preview} muted playsInline />
                ) : card.preview ? (
                  <img className="cf-card-preview" src={card.preview} alt="" />
                ) : null}
                <span className="cf-card-name">{card.name}</span>
                <div className="cf-actions cf-card-actions">
                  {ownKind === 'carousel' ? (
                    <>
                      <button type="button" className="acc-btn acc-btn--ghost" aria-label="Передвинуть кадр раньше" disabled={index === 0 || busy} onClick={() => moveOwnCard(index, index - 1)}>←</button>
                      <button type="button" className="acc-btn acc-btn--ghost" aria-label="Передвинуть кадр позже" disabled={index === ownCards.length - 1 || busy} onClick={() => moveOwnCard(index, index + 1)}>→</button>
                    </>
                  ) : null}
                  <button type="button" className="acc-btn acc-btn--ghost" disabled={busy} onClick={() => {
                    releaseOwnCards([card]);
                    setOwnCards((current) => current.filter((item) => item.id !== card.id));
                  }}>Убрать</button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="cf-muted">Карточки можно перетащить. Первая уйдёт первой.</p>
        )}
        <div className="cf-actions">
          <button type="submit" className="btn btn-black" disabled={busy || !ownAccount || !ownCards.length}>Поставить в очередь</button>
        </div>
      </form>

      <div className="ubt-panel">
        <FeatureToggle
          title={settings.enabled ? 'Автоматическая генерация включена' : 'Автоматическая генерация на паузе'}
          description={
            settings.sandbox_mode
              ? 'Песочница: ролики собираются и уникализируются, в соцсети не уходят.'
              : 'Боевой режим: публикация на прогретые аккаунты в окне и с лимитами.'
          }
          checked={Boolean(settings.enabled)}
          onChange={persistEnabled}
          disabled={busy}
        />
        {nextSlot.at ? (
          <p className="cf-muted">
            Следующий слот очереди: {formatWhen(nextSlot.at)}
            {nextSlot.in_window ? '' : ' · сейчас вне окна публикаций'}
            {nextSlot.sandbox_mode ? ' · песочница' : ''}
          </p>
        ) : null}
      </div>

      {(readiness.items || []).length ? (
        <div className="ubt-panel">
          <div className="ubt-panel-header">
            <div>
              <h2>Готовность</h2>
              <p>Чеклист перед автономным циклом.</p>
            </div>
          </div>
          <ul className="cf-readiness">
            {readiness.items.map((item) => (
              <li key={item.code} className={`cf-readiness__item cf-readiness__item--${item.level}`}>
                {item.text}
                {item.code === 'product' || item.code === 'audience' ? (
                  <>
                    {' '}
                    <Link to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_CONTENT_FACTORY_SETTINGS(id)}>Открыть настройки</Link>
                  </>
                ) : null}
                {item.code === 'accounts' ? (
                  <>
                    {' '}
                    <Link to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_CONTENT_FACTORY_ACCOUNTS(id)}>Подключить</Link>
                  </>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="ubt-kpi-grid">
        <div className="ubt-kpi"><strong>{kpis.posted ?? 0}</strong><span>Опубликовано</span></div>
        <div className="ubt-kpi"><strong>{kpis.sandbox ?? 0}</strong><span>В песочнице</span></div>
        <div className="ubt-kpi"><strong>{kpis.in_flight ?? 0}</strong><span>В конвейере</span></div>
        <div className="ubt-kpi"><strong>{kpis.views ?? 0}</strong><span>Просмотры</span></div>
        <div className="ubt-kpi"><strong>{money(kpis.token_spend_usd)}</strong><span>Токены всего</span></div>
      </div>

      <div className="ubt-health-grid">
        <div className="ubt-kpi ubt-kpi--soft"><strong>{kpis.likes ?? 0}</strong><span>Лайки</span></div>
        <div className="ubt-kpi ubt-kpi--soft"><strong>{money(kpis.token_spend_month_usd)}</strong><span>Токены за месяц</span></div>
        <div className={`ubt-kpi ubt-kpi--soft${kpis.accounts_warming ? ' ubt-kpi--warn' : ''}`}>
          <strong>{kpis.accounts_warming ?? 0}</strong>
          <span>На прогреве</span>
        </div>
        <div className={`ubt-kpi ubt-kpi--soft${kpis.accounts_risk ? ' ubt-kpi--danger' : ' ubt-kpi--ok'}`}>
          <strong>{kpis.accounts_risk ?? 0}</strong>
          <span>Риск теневого бана</span>
        </div>
      </div>

      <div className="ubt-panel">
        <div className="ubt-panel-header">
          <div>
            <h2>Ролики</h2>
            <p>Хук, раскадровка, уникализация и ссылки после публикации.</p>
          </div>
        </div>
        <div className="cf-chips">
          {CF_VIDEO_FILTERS.map((item) => (
            <button
              key={item.id || 'all'}
              type="button"
              className={`nc-chip${statusFilter === item.id ? ' is-on' : ''}`}
              onClick={() => setStatusFilter(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        {videos.length === 0 ? (
          <p className="ubt-empty">Пока пусто. Заполните бриф и нажмите «Сгенерировать сейчас».</p>
        ) : (
          <div className="cf-video-list">
            {videos.map((video) => {
              const open = openId === video.id;
              const posts = video.posts || [];
              const checking = video.extra?.worker_active || posts.some((post) => post.status === 'processing');
              const needsVerification = posts.some((post) => post.status === 'sending' || post.uniqualization_applied?.verification_required);
              const canRetry = ['failed', 'skipped', 'draft'].includes(video.status) || posts.some((post) => post.status === 'failed') || needsVerification;
              return (
                <div key={video.id} className="cf-video-card">
                  <button type="button" className="cf-video-toggle" aria-expanded={open} onClick={() => toggleVideo(video)}>
                    <span>
                      <strong>{video.hook || video.idea || `Ролик #${video.id}`}</strong>
                      <span className="cf-muted">
                        {(video.extra?.media_kind === 'carousel' ? 'Карусель' : 'Видео')}
                        {video.extra?.soundtrack?.mode ? ` · звук: ${video.extra.soundtrack.mode}` : ''}
                        {' · '}{video.content_format} · {video.visual_style} · {video.duration_seconds}с · {video.aspect_ratio}
                      </span>
                    </span>
                    <span className={`cf-tag${video.status === 'failed' ? ' cf-tag--danger' : ['posted', 'sandbox'].includes(video.status) ? ' cf-tag--ok' : ''}`}>
                      {CF_STATUS[video.status] || video.status}
                    </span>
                  </button>
                  <div className="cf-meta">
                    <span>{formatWhen(video.created_at)}</span>
                    <span>{money(video.token_cost_usd)}</span>
                    <span>{video.views || 0} просмотров</span>
                    {(video.extra?.clip_plan || []).length ? (
                      <span>
                        Клипы {video.extra.clips_done || 0}/{video.extra.clip_plan.length}
                        {video.extra.stitched ? ' · склеено' : ''}
                      </span>
                    ) : null}
                    {(video.posts || []).map((post) => (
                      <span key={post.id}>{post.platform}: {CF_STATUS[post.status] || post.status}</span>
                    ))}
                  </div>
                  {open ? (
                    <div>
                      <p className="cf-muted">Сценарий</p>
                      <pre className="cf-script">{video.script || '—'}</pre>
                      {(video.storyboard || []).length ? (
                        <div>
                          <p className="cf-muted">Раскадровка</p>
                          {video.storyboard.map((scene, index) => (
                            <div className="cf-scene" key={`${video.id}-s-${index}`}>
                              <strong>{scene.duration ? `${scene.t ?? 0}–${(scene.t || 0) + scene.duration}с` : `${scene.t ?? index}с`}</strong>
                              <div>
                                <div>{scene.visual}</div>
                                <div className="cf-muted">{scene.voiceover}</div>
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : null}
                      {video.extra?.note ? <p className="cf-muted">{video.extra.note}</p> : null}
                      {(video.extra?.clip_plan || []).length ? (
                        <>
                          <div className="cf-bar" title={`Клипы ${video.extra.clips_done || 0}/${video.extra.clip_plan.length}`}>
                            <span style={{ width: `${Math.round(((video.extra.clips_done || 0) / video.extra.clip_plan.length) * 100)}%` }} />
                          </div>
                          <div className="cf-meta">
                            {video.extra.clip_plan.map((clip, index) => (
                              <span key={`${video.id}-clip-${index}`}>
                                {index + 1}/{video.extra.clip_plan.length}: {clip.status === 'rendered' ? 'готов' : clip.status === 'rendering' ? 'рендер' : clip.status || 'ждёт'} ({clip.duration}с)
                              </span>
                            ))}
                          </div>
                        </>
                      ) : null}
                      {video.preview ? <p className="cf-muted">Это раскадровка, не готовый файл.</p> : null}
                      {video.extra?.slide_urls?.length ? (
                        <div className="cf-cards">
                          {video.extra.slide_urls.map((url, index) => (
                            <img key={url} className="cf-card-preview" src={url} alt={`Кадр ${index + 1}`} loading="lazy" />
                          ))}
                        </div>
                      ) : null}
                      {video.video_url ? (
                        <div className="cf-player">
                          <video src={video.video_url} poster={video.thumbnail_url || undefined} controls playsInline />
                          <p>
                            <a href={video.video_url} target="_blank" rel="noreferrer">Открыть файл</a>
                          </p>
                        </div>
                      ) : null}
                      {(video.posts || []).map((post) => (
                        <p key={`p-${post.id}`} className="cf-muted">
                          {post.platform}: {post.status === 'sandbox'
                            ? 'песочница — в сеть не публиковали'
                            : post.posted_url ? (
                              <a href={post.posted_url} target="_blank" rel="noreferrer">{post.posted_url}</a>
                            ) : (post.hold_reason || CF_STATUS[post.status] || post.status)}
                          {` · ${post.views} views / ${post.likes} likes`}
                        </p>
                      ))}
                      {video.last_error ? <p className="form-hint form-hint--error">{video.last_error}</p> : null}
                      {video.extra?.hold_reason && !video.last_error ? (
                        <p className="cf-muted">{video.extra.hold_reason}</p>
                      ) : null}
                      {canRetry ? (
                        <div className="cf-actions">
                          <button type="button" className="acc-btn acc-btn--ghost" disabled={busy || checking} onClick={() => handleRetry(video.id, needsVerification)}>
                            {needsVerification ? 'Проверить и повторить' : 'Повторить'}
                          </button>
                        </div>
                      ) : null}
                      {['queued', 'ready', 'failed', 'rendering', 'posting'].includes(video.status) ? (
                        <div className="cf-actions">
                          <button type="button" className="acc-btn acc-btn--ghost" disabled={busy || checking} onClick={() => handleSkip(video.id)}>
                            Пропустить
                          </button>
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="ubt-panel">
        <div className="ubt-panel-header">
          <h2>Расход токенов</h2>
        </div>
        {tokens.length === 0 ? (
          <p className="ubt-empty">Пока нет списаний.</p>
        ) : (
          <table className="ubt-table">
            <thead>
              <tr>
                <th>Когда</th>
                <th>Операция</th>
                <th>Модель</th>
                <th>Токены</th>
                <th>Стоимость</th>
              </tr>
            </thead>
            <tbody>
              {tokens.map((row) => (
                <tr key={row.id}>
                  <td>{formatWhen(row.created_at)}</td>
                  <td>{row.operation}</td>
                  <td>{row.model || row.provider}</td>
                  <td>{(row.prompt_tokens || 0) + (row.completion_tokens || 0)}</td>
                  <td>{money(row.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};

export default CustomAutomationContentFactoryResultsPage;
