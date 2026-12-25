FROM nginx:alpine AS public
RUN apk upgrade --no-cache

FROM public AS admin
COPY nginx/admin.conf /etc/nginx/templates/default.conf.template
COPY frontend/public/assets/logo.svg /usr/share/nginx/html/assets/logo.svg
COPY admin/public/ /usr/share/nginx/html/
