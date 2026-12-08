import React, { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import customService from '../../../services/customService';
import { NAVIGATION_ROUTES } from '../../../config/constants';
import { ACTION_LABELS, DASHBOARD_ACTIVITY_GROUP, DASHBOARD_ACTIVITY_KEYS } from './activityLabels';
import { ubtModulePath } from './customNav';
import '../../../styles/projectDashboard.css';
import '../../../styles/projectCRMPage.css';
import '../../../styles/customSolutionNav.css';
import '../../../styles/customAccountManager.css';

const STATUS_ORDER = ['new', 'warming', 'qualified', 'transferred', 'processing', 'converted', 'lost', 'spam'];
const STATUS_LABELS = {
  new: 'Новый',
  warming: 'Согрев',
  qualified: 'Квалифицирован',
  transferred: 'Передан',
  processing: 'В обработке',
  converted: 'Конвертирован',
  lost: 'Потерян',
  spam: 'Спам',
};

const CustomAutomationDashboardPage = () => {
  const { id } = useParams();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!id) {
      return;
    }
    customService
      .getAutomationDashboard(id)
      .then(setData)
      .catch((err) => setError(err.message));
  }, [id]);

  if (!data && !error) {
    return (
      <div className="project-dashboard project-dashboard--loading">
        <div className="dashboard-loading">
          <div className="dashboard-spinner" />
          <p>Загрузка дашборда...</p>
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="project-dashboard">
        <div className="dashboard-error">
          <p>{error || 'Не удалось загрузить данные'}</p>
        </div>
      </div>
    );
  }

  const funnel = STATUS_ORDER
    .map((status) => [STATUS_LABELS[status], data.leads?.by_status?.[status] || 0])
    .filter(([, count]) => count > 0);
  const grouped24h = {};
  Object.entries(data.actions?.last_24h || {}).forEach(([key, count]) => {
    const group = DASHBOARD_ACTIVITY_GROUP[key];
    if (!group || !count) {
      return;
    }
    grouped24h[group] = (grouped24h[group] || 0) + count;
  });
  const actions24h = DASHBOARD_ACTIVITY_KEYS
    .filter((key) => grouped24h[key])
    .map((key) => [ACTION_LABELS[key], grouped24h[key]]);

  const health = data.accounts || {};
  const dmpPurchased = data.dmp?.purchased || 0;
  const dmpCost = data.dmp?.cost_rub;
  const sasha = data.sasha || {};
  const showSasha = (sasha.uploaded || 0) > 0 || (sasha.calls || 0) > 0 || (sasha.committed_leads || 0) > 0;
  const showDmp = Boolean(data.is_dmp_one_enabled)
    || data.solution_kind === 'dmp_bot'
    || dmpPurchased > 0
    || Number(dmpCost) > 0
    || showSasha;

  return (
    <div className="ubt-page">
      <div className="ubt-hero">
        <div>
          <h1>Общий дашборд</h1>
          <p>{data.client_name || data.name || `Решение #${data.automation_id}`}</p>
        </div>
        <Link className="acc-btn acc-btn--ghost" to={ubtModulePath(id, 'stats')}>Моя статистика</Link>
      </div>

      <div className="ubt-kpi-grid">
        <div className="ubt-kpi">
          <strong>{data.actions?.total ?? 0}</strong>
          <span>Сообщений</span>
        </div>
        <div className="ubt-kpi">
          <strong>{data.leads?.total ?? 0}</strong>
          <span>Лидов</span>
        </div>
        <div className="ubt-kpi">
          <strong>{data.leads?.by_status?.transferred ?? 0}</strong>
          <span>Передано</span>
        </div>
        <div className="ubt-kpi">
          <strong>{health.active ?? 0}</strong>
          <span>Активные аккаунты</span>
        </div>
      </div>

      <div className={`ubt-health${showDmp ? '' : ' ubt-health--solo'}`}>
        <div className="ubt-panel">
          <div className="ubt-panel-header">
            <div>
              <h2>Состояние аккаунтов</h2>
              <p>Проблемы лучше смотреть в статистике, здесь только сводка.</p>
            </div>
            <Link className="acc-btn acc-btn--ghost" to={ubtModulePath(id, 'accounts')}>Аккаунты</Link>
          </div>
          <div className="ubt-health-grid">
            <div className={`ubt-kpi ubt-kpi--soft${(health.revoked ?? 0) > 0 ? ' ubt-kpi--warn' : ''}`}>
              <strong>{health.revoked ?? 0}</strong>
              <span>Сессия отозвана</span>
            </div>
            <div className={`ubt-kpi ubt-kpi--soft${(health.spamblocked ?? 0) > 0 ? ' ubt-kpi--warn' : ''}`}>
              <strong>{health.spamblocked ?? 0}</strong>
              <span>Спамблок по данным системы</span>
            </div>
            <div className={`ubt-kpi ubt-kpi--soft${(health.frozen ?? 0) > 0 ? ' ubt-kpi--warn' : ''}`}>
              <strong>{health.frozen ?? 0}</strong>
              <span>Заморожены</span>
            </div>
            <div className={`ubt-kpi ubt-kpi--soft${(health.banned ?? 0) > 0 ? ' ubt-kpi--danger' : ''}`}>
              <strong>{health.banned ?? 0}</strong>
              <span>Баны</span>
            </div>
          </div>
        </div>
        {showDmp ? (
          <div className="ubt-panel">
            <div className="ubt-panel-header">
              <div>
                <h2>DMP и Sasha AI</h2>
                <p>Закупки номеров и результаты прозвона.</p>
              </div>
              <div className="settings-actions">
                <Link className="acc-btn acc-btn--ghost" to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_DMP(id)}>Дашборд DMP</Link>
                {showSasha ? (
                  <Link className="acc-btn acc-btn--ghost" to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_DMP_SASHA(id)}>Прозвон</Link>
                ) : null}
              </div>
            </div>
            <div className="ubt-health-grid">
              <div className="ubt-kpi ubt-kpi--soft ubt-kpi--ok">
                <strong>{dmpPurchased}</strong>
                <span>Куплено</span>
              </div>
              <div className="ubt-kpi ubt-kpi--soft">
                <strong>{dmpCost === undefined || dmpCost === null ? '—' : `${dmpCost} ₽`}</strong>
                <span>Расход</span>
              </div>
              <div className="ubt-kpi ubt-kpi--soft ubt-kpi--ok">
                <strong>{sasha.committed_leads ?? 0}</strong>
                <span>Лиды Саши</span>
              </div>
              <div className="ubt-kpi ubt-kpi--soft">
                <strong>{sasha.avg_quality == null ? '—' : sasha.avg_quality}</strong>
                <span>Прогрев</span>
              </div>
            </div>
          </div>
        ) : null}
      </div>

      <div className="ubt-split">
        <div className="ubt-panel">
          <div className="ubt-panel-header">
            <h2>Воронка лидов</h2>
          </div>
          {funnel.length === 0 ? (
            <p className="ubt-empty">Пока нет лидов.</p>
          ) : (
            <div className="dashboard-hchart dashboard-hchart--metrics">
              {funnel.map(([label, count]) => (
                <div key={label} className="dashboard-hchart-row">
                  <span className="dashboard-hchart-label">{label}</span>
                  <div className="dashboard-hchart-bars">
                    <div className="dashboard-hchart-bar-track dashboard-hchart-bar-track--single">
                      <div className="dashboard-hchart-bar-fill">
                        <div
                          className="dashboard-hchart-bar dashboard-hchart-bar--leads"
                          style={{ width: `${Math.round((count / (data.leads.total || 1)) * 100)}%` }}
                        />
                      </div>
                    </div>
                    <span className="dashboard-hchart-value">{count}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="ubt-panel">
          <div className="ubt-panel-header">
            <h2>Активность за 24 часа</h2>
            <Link to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_ACTIVITY(id)} className="acc-btn acc-btn--ghost">
              Все
            </Link>
          </div>
          {actions24h.length === 0 ? (
            <p className="ubt-empty">Нет действий за сутки.</p>
          ) : (
            <table className="ubt-table">
              <tbody>
                {actions24h.map(([label, count]) => (
                  <tr key={label}>
                    <td>{label}</td>
                    <td>{count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      <div className="ubt-panel">
        <div className="ubt-panel-header">
          <h2>Последние диалоги</h2>
        </div>
        {!data.leads?.recent?.length ? (
          <p className="ubt-empty">Диалогов пока нет.</p>
        ) : (
          <table className="ubt-table">
            <thead>
              <tr>
                <th>Контакт</th>
                <th>Статус</th>
                <th>Источник</th>
              </tr>
            </thead>
            <tbody>
              {data.leads.recent.map((lead) => (
                <tr key={lead.id}>
                  <td>
                    <Link to={NAVIGATION_ROUTES.CUSTOM_AUTOMATION_LEAD_CHAT(id, lead.id)}>
                      {lead.contact_value || lead.full_name || `Лид #${lead.id}`}
                    </Link>
                  </td>
                  <td>{STATUS_LABELS[lead.status] || lead.status}</td>
                  <td>{lead.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};

export default CustomAutomationDashboardPage;
