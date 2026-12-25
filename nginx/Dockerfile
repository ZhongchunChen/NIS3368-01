FROM nginx:alpine AS public
RUN apk upgrade --no-cache

FROM public AS admin
COPY nginx/admin.conf /etc/nginx/templates/default.conf.template
COPY frontend/public/assets/logo.svg /usr/share/nginx/html/assets/logo.svg
COPY admin/public/ /usr/share/nginx/html/
# A private checkout or build context may have a restrictive umask.
RUN chmod -R a+rX /usr/share/nginx/html
