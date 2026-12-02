location ^~ /api/custom/content-factory/media/ {
    proxy_pass http://$rsd_backend_upstream;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    error_log /var/log/nginx/error.log crit;
}

location ^~ /media/content_factory/ {
    proxy_pass http://$rsd_backend_upstream;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    error_log /var/log/nginx/error.log crit;
}
