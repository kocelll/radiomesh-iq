#pragma once
#include <QByteArray>
QByteArray aesEcb(const QByteArray& key,const QByteArray& data,bool encrypt);
QByteArray aesCtr(const QByteArray& key,QByteArray nonce,const QByteArray& data);
