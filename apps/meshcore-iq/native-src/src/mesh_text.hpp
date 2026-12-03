#pragma once
#include <QByteArray>
#include <QJsonObject>
#include <QList>
#include <QString>
struct MeshChannel {QString name;QByteArray key;};
QList<MeshChannel> loadMeshChannels(const QString& path);
QString defaultMeshKeysPath();
class MeshTextDecoder {
public:
    explicit MeshTextDecoder(QList<MeshChannel> channels);
    QJsonObject enrich(QJsonObject record)const;
private:
    struct Channel {QString name;QByteArray secret;quint8 hash;};
    QList<Channel> channels_;
};
