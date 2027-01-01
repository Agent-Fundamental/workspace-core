'use strict';
const language = location.hash === '#en' ? 'en' : 'vi';
document.querySelector('iframe').srcdoc = '<!doctype html><html lang="' + language + '">' + document.querySelector('template').innerHTML;
